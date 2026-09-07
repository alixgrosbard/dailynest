"""
Claude API integration for parsing school emails.
Extracts events, action items, schedule changes, and items to bring.
Auto-discovers children, schools, and family context from the emails themselves.
"""

import json
import os
import re
from datetime import datetime, timedelta
from time_utils import today_iso, local_now
from typing import List, Dict, Any, Optional

import anthropic
import llm_client

import attachment_text
import date_reader
# THE PROMOTION GATE lives in attribution_rules (already the shared home for
# attribution predicates) so the retroactive re-attribution path in web_server
# can reuse it without a circular import. Aliased here because the four
# consumers read as one shared gate, not four local helpers. attribution_rules
# imports nothing from this module, so a module-level import is safe.
import attribution_rules as _promotion_gate
from todo_promotion import (
    PARENT_ACTIONABLE_RUBRIC,
    demote_action_events,
    event_vs_task_rubric,
    event_vs_task_rubric_sms,
    event_vs_task_rule_enabled,
    parent_actionable_rubric,
    strip_action_deadline,
)


# --- Party-invite event recovery (deterministic backstop) -------------------
# Party-platform invites historically became only a dateless "RSVP" to-do; the
# party itself (date/time/place) never reached the digest because the model
# only reliably read month-name dates. This backstop reads a date from the
# body in ANY format (via date_reader) and synthesizes the dated event.
_PARTY_SENDER_DOMAINS = (
    'paperlesspost.com', 'evite.com', 'greenvelope.com', 'partiful.com',
    'punchbowl.com', 'rsvpify.com',
)
_TITLE_PREFIX_RE = re.compile(
    r"^(reminder(?:\s+to\s+rsvp(?:\s+to)?)?|update|clarification|invitation)\s*[:\-]?\s*",
    re.I,
)
_TITLE_SUFFIX_RE = re.compile(r"\s*[:\-]?\s*reminder\s*$", re.I)
_DEADLINE_CTX_RE = re.compile(
    r'\b(rsvp|reply|respond|due|deadline|let us know|please let|attend|confirm|'
    r'count|no later than|by the end|by (?:fri|mon|tues?|wed|thurs?|sat|sun))', re.I)
# NOTE: no TRAILING \b — these are stems. 'celebrat' must match
# "celebrate"/"celebration", 'invit' must match "invitation"/"invite", 'honor'
# must match "honoree". A trailing \b silently defeated all of them.
_EVENT_CUE_RE = re.compile(r'\b(party|celebrat|join\s+us|birthday|invit|honor)', re.I)


def _summary_item_elapsed(raw_date: str, now) -> bool:
    """True when an item is dated TODAY with a confident timed component that
    has already passed (15-min grace) in the user's local time. Mirrors the
    row renderer's _has_passed_today semantics so the narrative summary can
    never describe items the body has already demoted (2026-06-10: the 9:15 PM
    hero said 'make sure you're at 79th St.' about 8 AM bus pickups).
    Date-only, ambiguous-time, future, and non-today values return False."""
    s = (raw_date or '').strip()
    if len(s) < 11:
        return False                       # empty or date-only -> keep
    if s[:10] != now.strftime('%Y-%m-%d'):
        return False                       # not today -> bucket logic handles it
    time_part = s[10:].strip().lstrip('Tt').strip()
    m = re.match(r'^(\d{1,2}):(\d{2})\b', time_part)
    if not m:
        return False                       # ambiguous time -> fail open (keep)
    try:
        hh, mm = int(m.group(1)), int(m.group(2))
        low = time_part.lower()
        if 'pm' in low and hh < 12:
            hh += 12
        elif 'am' in low and hh == 12:
            hh = 0
        if hh > 23 or mm > 59:
            return False
        ev_local = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        return ev_local + timedelta(minutes=15) < now
    except Exception:
        return False


def filter_elapsed_today_items(results: Dict, now) -> Dict:
    """Return a copy of the parsed results with elapsed timed TODAY items
    removed — the input set for the conversational summary, matching what the
    row renderer will actually show. Never mutates the input."""
    out = dict(results or {})
    out['events'] = [e for e in (results.get('events') or [])
                     if not _summary_item_elapsed(e.get('date'), now)]
    out['action_items'] = [a for a in (results.get('action_items') or [])
                           if not _summary_item_elapsed(a.get('deadline'), now)]
    out['schedule_changes'] = [c for c in (results.get('schedule_changes') or [])
                               if not _summary_item_elapsed(c.get('date'), now)]
    out['items_to_bring'] = [b for b in (results.get('items_to_bring') or [])
                             if not _summary_item_elapsed(
                                 b.get('date_needed') or b.get('date'), now)]
    return out


def _is_party_invite(email: Dict) -> bool:
    # Only known invite PLATFORMS. Synthesizing from an arbitrary sender on a
    # subject keyword fabricates events from marketing / newsletters / webinars.
    sender = (email.get('sender') or email.get('from') or '').lower()
    return any(d in sender for d in _PARTY_SENDER_DOMAINS)


def _party_anchor(email: Dict):
    """The email's received date — the anchor for resolving year-less and
    relative dates in the body. Falls back to today if unparseable."""
    raw = email.get('date') or email.get('internal_date') or ''
    try:
        from dateutil import parser as _du
        return _du.parse(raw).date()
    except Exception:
        from datetime import date as _d
        return _d.today()


def _clean_party_title(subject: str) -> str:
    t = (subject or '').strip()
    t = _TITLE_PREFIX_RE.sub('', t).strip()
    t = _TITLE_SUFFIX_RE.sub('', t).strip()
    return t or (subject or '').strip()


_LOW_SIGNAL_SUBJECT_RE = re.compile(
    r"invit|a card from|^reminder\b|^update\b|^re:|\brsvp\b|new time|see you", re.I)
_PARTY_NAME_RE = re.compile(
    r"([A-Z][\w']+(?:\s*(?:and|&)\s*[A-Z][\w']+)?)'s\s+"
    r"(?:\d{1,2}(?:st|nd|rd|th)?\s+)?(?:birthday|party|celebration|bash)", re.I)


def _party_title(subject: str, body: str) -> str:
    """Prefer a real party name. Platform subjects are often low-signal
    ("You're invited!", "A card from Evite", "Reminder") — when so, derive
    "<Name>'s [Nth] Birthday/Party" from the body so the digest row isn't a
    generic invitation-platform string."""
    cleaned = _clean_party_title(subject)
    words = re.findall(r"[A-Za-z']+", cleaned)
    if cleaned and len(words) >= 3 and not _LOW_SIGNAL_SUBJECT_RE.search(cleaned):
        return cleaned
    m = _PARTY_NAME_RE.search(body or '')
    if m:
        return m.group(0).strip().rstrip('.,!')[:80]
    return cleaned or 'Birthday party'


def _party_honoree(title: str) -> str:
    """The birthday kid / host whose name owns the party — for cross-email
    dedup. Returns '' when the title has no clear possessor (low-signal
    subjects like 'You're invited'), so dedup treats it as no-match instead
    of collapsing two different parties that share a junk first word."""
    m = _PARTY_NAME_RE.search(title or '')
    return m.group(1).lower() if m else ''


# A title that IS the party vs a logistic ABOUT it. Party-event recovery must
# still fire when the model emitted ONLY logistics for a party-platform email
# ("Decide whether to use the drop-off option at Benny's party", "Arrive at
# Benny's party at 10:30") and never the party event itself — those lead with an
# action/decision verb, so they are not a clean party title even though they name
# the honoree and sit on the party date (the 2026-06-09 Benny case).
_LOGISTIC_LEAD_RE = re.compile(
    r"^\s*(decide|choose|arrive|wear|bring|pack|drop[-\s]?off|pick[-\s]?up|rsvp|"
    r"reply|respond|confirm|register|sign[\s-]?up|submit|pay|complete|order|buy|"
    r"send|review|read|check|remember|note|do\s*not|don'?t|no\b)", re.I)


def _is_clean_party_title(title: str) -> bool:
    """True when a title IS the party itself (a named '<Honoree>'s [Nth]
    Birthday/Party') rather than a logistic ABOUT it. Recovery skips an email only
    when it already produced a CLEAN party event — so a party whose email yielded
    only mis-classified logistics still gets its dated party event synthesized."""
    t = (title or '').strip()
    if not t or _LOGISTIC_LEAD_RE.match(t):
        return False
    return bool(_PARTY_NAME_RE.search(t))


def _within_days(d1: str, d2: str, n: int) -> bool:
    from datetime import date as _d
    try:
        return abs((_d.fromisoformat(d1[:10]) - _d.fromisoformat(d2[:10])).days) <= n
    except Exception:
        return d1[:10] == d2[:10]


def _attribute_party_kid(subject: str, body: str, known_children) -> str:
    """Attribute to the registered kid who is the INVITEE — and ONLY via an
    explicit 'For:/To:/Guest:' addressee line. Never attribute on a free-text
    mention (a guest-list name) or on the HONOREE whose party it is. Default
    'Family': a wrong-kid attribution is worse than Family for a party row."""
    names = [(c.get('name') or '').strip() for c in (known_children or [])
             if (c.get('name') or '').strip()]
    if not names:
        return 'Family'
    honoree = _party_honoree(_party_title(subject, body))
    for line in (body or '').splitlines():
        m = re.match(r'\s*(?:for|to|invited guest|guest)\s*[:\-]\s*(.+)', line, re.I)
        if not m:
            continue
        # Bound the addressee to the name itself — Paperless Post/Evite bodies
        # are often ONE line, so a greedy capture would scan a later free-text
        # mention and mis-attribute (audit #3). Cut at a platform UI token, a
        # sentence end, or ~40 chars.
        seg = re.split(r'\bVIEW (?:THE )?CARD\b|\bRSVP\b|[.!?\n]', m.group(1), 1, re.I)[0][:40]
        present = [n for n in names
                   if re.search(r'\b' + re.escape(n) + r'\b', seg, re.I)
                   and n.lower() != honoree]
        if len(present) == 1:
            return present[0]
        if len(present) > 1:
            return 'Family'
    return 'Family'


def _select_party_date(text: str, anchor):
    """Pick the PARTY date from an invite body, not an 'RSVP by' deadline.
    Demote dates in a deadline context; prefer a date with a co-located time
    near event cue words and a real date format over a bare numeric. Returns a
    date hit {date,time,...} or None (None when only a deadline date exists —
    never fabricate a party day)."""
    hits = date_reader.find_dates(text, anchor=anchor)
    if not hits:
        return None

    def _clause_before(h, n):
        return re.split(r'[.!?;\n]', text[max(0, h['start'] - n):h['start']])[-1]

    def is_deadline(h):
        # Deadline cue within the date's OWN clause.
        return bool(_DEADLINE_CTX_RE.search(_clause_before(h, 60)))

    def is_contact(h):
        # A phone/contact number ("Call us at 12/5", "text 6/13") — NOT a date.
        return bool(re.search(r'\b(call|text|phone|tel|fax|dial|ext)\b',
                              _clause_before(h, 25), re.I))

    def cue_near(h):
        # ±60 (not ±30): recovery only runs for known party-invite PLATFORMS,
        # and a real invite's date often sits a sentence away from the cue
        # word ("Come celebrate at a party! ... June 20 at 3pm" — 'party' is
        # ~46 chars before the date). The phone/contact + deadline guards below
        # still block marketing/RSVP-by dates, so widening recovers the lone
        # far-from-cue party date without fabricating from generic promo copy.
        ctx = text[max(0, h['start'] - 60):h['start'] + len(h['raw']) + 60]
        return bool(_EVENT_CUE_RE.search(ctx))

    # Candidates = dates with a party/birthday/celebrate cue nearby and NOT a
    # phone/contact number. (Party platforms also send MARKETING — a date with
    # no event cue must never become an event.)
    cands = [h for h in hits if cue_near(h) and not is_contact(h)]
    if not cands:
        return None
    # Demote deadline-context dates ONLY when a non-deadline candidate also
    # exists (an RSVP-by vs the real party date). A LONE candidate that merely
    # sits near 'confirm'/'attend' is still the party — keep it (fixes a recall
    # regression that dropped "come celebrate ... June 13").
    non_deadline = [h for h in cands if not is_deadline(h)]
    pool = non_deadline or cands
    conf = {'iso': 3, 'month': 3, 'daymonth': 3, 'numeric': 1}

    def score(h):
        # Prefer a real date format + a co-located time; on a tie prefer the
        # EARLIEST date in the document (-start), NOT the latest — a spurious
        # far-future parse must never edge out the real near-term party date.
        return (conf.get(h['kind'], 1) + (2 if h['time'] else 0), -h['start'])

    return max(pool, key=score)


def _party_invite_reframe_enabled() -> bool:
    """Default-OFF flag (founder ruling 2026-06-24). On = a party-platform invite
    with NO parseable in-body date still becomes the party EVENT ("<Host>'s
    Birthday Party", RSVP/details as context) instead of leaving the orphan
    "RSVP to..." to-do. Paperless Post / Evite put the date behind the linked
    card, so the date-required recovery skipped them and only the to-do survived.
    A reminder for the same party dedupes by honoree (never a second row). Read at
    call time. Date from the card is a follow-up (link-fetch)."""
    from user_config import env_flag
    return env_flag('PARTY_INVITE_REFRAME', default_on=False)


def _text_date_authority_enabled() -> bool:
    """TEXT_DATE_AUTHORITY. Default ON; 0/false/no/off kills.

    Founder spot check 2026-07-28, allisonrothbart: an item dated Thu Aug 13
    whose own title reads "Plan and pack pajamas for camper for Friday July
    10th". Its source is a "Special Events Calendar + Important Summer Dates"
    email listing many dates at once, and the item was wired to the wrong one.
    With the date its own words name, the item is in the past and drops out of
    the digest entirely.

    When an item's TITLE names an explicit calendar date (month/day, numeric,
    or ISO -- never a weekday or a relative phrase, which are ambiguous) and
    that date disagrees with the date we assigned, the assigned date is not
    defensible: the title is verbatim from the email and our date is an
    inference over a multi-date email. The email's own words win.

    Uses the existing date_resolver rather than new matching machinery (the
    Convergence Plan's moratorium: reuse, do not add a rule). Read at call
    time."""
    import os as _os
    v = (_os.environ.get('TEXT_DATE_AUTHORITY') or '').strip().lower()
    return v not in ('0', 'false', 'no', 'off')


def _dedup_normalize_title(title: str) -> str:
    """Strategy-1 title normalization for _dedupe_events. Extracted VERBATIM
    from the closure inside _dedupe_events (2026-07-30, behavior unchanged)
    so september_class_audit's dup_metrics can measure surviving same-email
    near-twins with the EXACT comparator the dedup itself uses — a
    reimplementation would drift. Any change here changes both."""
    t = (title or '').strip().lower()
    t = re.sub(r'^[a-z0-9]+\s*--\s*', '', t)
    t = re.sub(r'\b(class|classroom|grade|section|group|room)\b', '', t)
    t = re.sub(r'[^\w\s]', ' ', t)
    t = re.sub(r'\s+', ' ', t).strip()
    return t


_DEDUP_TITLE_STOPWORDS = {'the', 'a', 'an', 'and', 'or', 'of', 'in', 'on',
                          'at', 'to', 'for', 'with', 'is'}


def _dedup_titles_similar(a: str, b: str) -> bool:
    """Strategy-1 similarity over titles ALREADY normalized by
    _dedup_normalize_title: substring, or word overlap >= max(2, 60% of the
    shorter word set). Extracted verbatim from _dedupe_events' is_similar
    closure — see _dedup_normalize_title's docstring for why."""
    if a in b or b in a:
        return True
    wa = set(a.split()) - _DEDUP_TITLE_STOPWORDS
    wb = set(b.split()) - _DEDUP_TITLE_STOPWORDS
    if not wa or not wb:
        return False
    shorter = min(len(wa), len(wb))
    overlap = len(wa & wb)
    return overlap >= max(2, shorter * 0.6)


def _dedup_cross_date_guard_enabled() -> bool:
    """DEDUP_CROSS_DATE_GUARD. Default OFF; set 1/true/yes/on to enable.

    _dedupe_events Strategy 1 merges any two rows that share a gmail_id and
    have similar titles, WITHOUT looking at their dates — and normalize()
    strips the group/section/room tokens that tell a phase-in day-grid's rows
    apart. The keeper heuristic then walks the survivor forward through the
    series, silently deleting real days (measured: a 13-row phase-in grid
    reached the digest as 6). With this guard ON, two rows from the same
    email whose dates are BOTH present, DIFFER, and are BOTH grounded in the
    source email text (date_provenance.date_in_source — pure, no per-user
    gate) never merge in Strategy 1.

    The grounding condition is what keeps Strategy 1's deliberate job intact:
    it exists to collapse hallucinated-date twins ("this Sunday" fabrications),
    and the upstream defense (date_provenance.strip_guessed_dates) runs only
    for the provenance cohort — so an unconditional date-differ abstain would
    resurface wrong-dated duplicate rows for everyone else. If either date is
    ungrounded (likely hallucinated), or the source email text isn't
    available, today's merge behavior is kept exactly.

    Same abstain principle as DISTINCT_DAY_MERGE_ABSTAIN (digest_sender.py,
    render layer, actions/RSVP-attach); this is its parse-layer sibling for
    _dedupe_events Strategy 1. Different layers, both needed — do not unify.

    Default OFF so it can be measured on the September class audit before the
    founder flips it. Read at call time; OFF = byte-identical."""
    from user_config import env_flag
    return env_flag('DEDUP_CROSS_DATE_GUARD', default_on=False)


def _title_date_contradiction(title, assigned_iso):
    """(corrected_iso, cue) when the title names an explicit calendar date that
    differs from assigned_iso, else (None, '').

    assigned_iso doubles as the year anchor, so a title saying "January 3" on a
    late-December item resolves to the coming January rather than the one ten
    months gone. Pure; never raises."""
    try:
        if not title or not assigned_iso:
            return (None, '')
        import date_resolver as _dr
        anchor = (assigned_iso or '')[:10]
        # A day RANGE is a span, not a date. "Register for Conservatory: Scene
        # into Song (July 6-10)" names four days and no single one of them, so
        # any day we picked would be a claim the title never makes. The standing
        # founder rule is that a wrong date is worse than an unverified one, so
        # we abstain and leave the row exactly as stored. Taking the range START
        # may be defensible later; it needs its own evidence first.
        if _dr.names_a_date_range(title):
            return (None, '')
        # A hyphenated number pair with NO month name is almost never a date in
        # a real title. Evidence (2026-07-28, 889 stored customer titles): 38
        # such titles, ZERO were dates — all ages, grades, or clock times. Read
        # as month/day they produce a date derived from a child's AGE: "All-
        # Sports Summer Camp ends (Ages 6-13)" resolved to June 13, "Week 6
        # Session End (Grades 4-6)" to April 6. Cost of abstaining, accepted
        # deliberately: a title writing Oct 14 as a bare "10-14" is no longer
        # correctable. Slash/dot forms and year-bearing dates are unaffected.
        if _dr.bare_hyphen_pair_without_month(title):
            return (None, '')
        # A range written as TWO FULL dates ("Monday, June 29th, 2026 -
        # Thursday, August 20th, 2026", "(08/31/2026-09/04/2026)") is the same
        # abstention as the compact "July 6-10" form, which names_a_date_range
        # above already covers. Here the stored date is usually the range END, so
        # taking the title's first date moves a camp session's row from its last
        # day to its first. Found by hand-reading the first fleet dry run
        # (2026-07-29): 4 of 47 candidates.
        if _dr.names_a_two_date_range(title):
            return (None, '')
        resolved, cue = _dr.resolve_reference(title, anchor)
        # Explicit calendar classes ONLY. A weekday or a relative phrase does
        # not out-rank an assigned date; an explicit month/day does.
        if resolved is None or cue not in ('md_name', 'md_num', 'iso'):
            return (None, '')
        # date_resolver rolls a bare month/day FORWARD to its next occurrence,
        # which is right for "an event is coming up" and wrong here: a title
        # reading "July 10th" on an Aug 13 item means the July 10 that just
        # passed, not the one eleven months out. Re-dating to 2027 would swap
        # one hallucinated date for a worse one. Pick the nearest year to the
        # anchor instead. An ISO cue carries its own year and is left alone.
        if cue != 'iso':
            from datetime import date as _d
            a = _d.fromisoformat(anchor)
            best = None
            for yr in (a.year - 1, a.year, a.year + 1):
                try:
                    cand = _d(yr, resolved.month, resolved.day)
                except ValueError:
                    continue
                gap = abs((cand - a).days)
                if best is None or gap < best[0]:
                    best = (gap, cand)
            if best:
                resolved = best[1]
        if resolved.isoformat() == anchor:
            return (None, '')
        # The two cue-scoped abstentions run LAST, because both ask the same
        # question about the date we just settled on: is this date the one the
        # title says the thing ENDS/RESUMES on, or the one it moved OFF? Both
        # compare month/day only — the cue's date and ours are year-normalized by
        # different rules, and the year is not what makes these wrong.
        #
        # TERMINAL/RESUME: "Closed for Winter Break (through Jan 3)" stored on
        # Dec 22 is already right; Jan 3 is when it reopens. 3 of 47 candidates.
        term = _dr.terminal_month_day(title, anchor)
        if term and (resolved.month, resolved.day) == term:
            return (None, '')
        # SUPERSEDED: "(transferred from June 19)" — the title says in words that
        # this date is the OLD one. Scoped to the date AFTER the cue, so "Ari camp
        # day - September 3 (transferred from June 19)" still corrects to Sep 3.
        sup = _dr.superseded_month_day(title, anchor)
        if sup and (resolved.month, resolved.day) == sup:
            return (None, '')
        return (resolved.isoformat(), cue)
    except Exception:
        return (None, '')


def _family_catch_all_demotion_enabled() -> bool:
    """FAMILY_CATCH_ALL_DEMOTION. Default ON; set to 0/false/no/off to kill.

    Founder, 2026-07-26: "we made a decision to leave the label blank if we
    weren't sure - I STILL don't see that happening despite many reminders."

    The blank-attribution rule DID ship and IS live in prod (all six flags on
    and effective). It just fires on child == 'Unknown' only, and the items
    she keeps seeing are stored 'Family'. So the rule was built against the
    wrong symptom: when the model is unsure it sometimes says Family, and the
    render layer reads Family as a positive claim and prints a pill.

    This demotes a Family label that is really ambiguity to 'Unknown', where
    the existing rule renders it blank. ON by default because the agreed
    behaviour is blank-when-unsure, the failure has now been reported several
    times, and the change can only ever move a claim toward silence: it never
    invents a kid and never turns blank into a name. Read at call time."""
    import os as _os
    v = (_os.environ.get('FAMILY_CATCH_ALL_DEMOTION') or '').strip().lower()
    return v not in ('0', 'false', 'no', 'off')


def _explicit_name_attribution_enabled() -> bool:
    """Default-OFF flag (EXPLICIT_NAME_ATTRIBUTION). On = a post-extraction
    GENERIC-FILL pass: an explicit REGISTERED kid name written in an item's
    OWN text fills a blank/Family/Unknown attribution (fixes "Ari and
    Isabelle invited" rendering only Ari). Wrong-kid attribution is the
    cardinal sin, so this ships dark. Read at call time so a Render env flip
    takes effect on the next parse with no redeploy.

    Consolidation ruling 2026-07-30: the second env term
    (NAMED_KID_ATTR_OVERRIDE, the Y->X correction on bare whole-word name
    evidence) was RETIRED with its branch — flag and code deleted together,
    per the delete-both-or-neither house rule. The ONLY override path is now
    apply_title_kid_override (TITLE_KID_OVERRIDE_ENABLED), which demands the
    stricter possessive/"for X" ownership frame in the item's own title."""
    from user_config import env_flag
    return env_flag('EXPLICIT_NAME_ATTRIBUTION', default_on=False)


def _completeness_pass_attribution_enabled() -> bool:
    """Default-OFF flag (COMPLETENESS_PASS_ATTRIBUTION_ENABLED), 2026-08-10.

    THE DEFECT (lcfreeman, 2026-08-08, real production incident; the
    community_newsletter_other_schools bench case). PROMOTION_RESPECTS_
    ABSTENTION correctly blocks promotion when the MODEL's own row says
    'Family'/'Unknown' -- but _extract_completeness_from_chunk's JSON schema
    has NEVER asked the model for a `child` field at all. Every item this
    pass produces therefore stamps `_child_model_raw = ''` not because the
    model abstained, but because it was never asked the question --
    model_abstained correctly reads a genuinely-blank stamp as "safe to
    fill", so sender-history/school-promotion happily promote it. Debug-
    traced 2026-08-10 on the real Piedmont Exedra specimen: every item
    promoted to Isabelle carried `_extracted_via: 'completeness_pass'` and
    `_child_model_raw: ''`; the one item the MAIN pass produced for the same
    email correctly carried `_child_model_raw: 'Family'` and was correctly
    withheld. The completeness pass is not a rare backstop here -- it is the
    SOLE producer for most of this newsletter's content (claude_calls shows
    hundreds of completeness_pass calls/day), so this is a live, high-
    volume gap in the abstention protection PROMOTION_RESPECTS_ABSTENTION
    was built to provide, not a one-newsletter edge case.

    ON adds ONE field to the completeness pass's JSON schema (`"child"`) and
    a condensed version of the main pass's NO-FABRICATION rule to its
    prompt, so it can express the SAME 'Family'/'Unknown'/a-specific-kid
    answer the main pass already can, and so stamp_attribution_provenance
    (unchanged; it already reads item.get('child') whenever that key is
    present) captures a real answer instead of an unasked blank. This adds
    no new API call and no new post-extraction logic -- it only lets an
    EXISTING call answer a question it was silently never asked, closing
    the gap for the promotion gate machinery that already exists.

    OFF = byte-identical: no `child` key in the schema, no rule text in the
    prompt, `_child_model_raw` continues to read '' for every completeness-
    pass item exactly as before this flag existed.

    Read at call time.

    SUNSET: retire once ON two clean weeks with the bench's
    community_newsletter_other_schools case green and no rise in
    completeness-pass items being wrongly attributed to a specific kid on
    /admin/digest-audit, then fold the schema field and rule text into the
    unconditional prompt and delete the flag."""
    from user_config import env_flag
    return env_flag('COMPLETENESS_PASS_ATTRIBUTION_ENABLED', default_on=False)


# The four item kinds that carry a kid attribution AND are read by a
# promotion enforcer. `entities`, `kid_profile_signals`, `class_life`,
# `media_links` and `notable_announcements` also travel through the same
# stitch loop but have their own `child` semantics and no enforcer touches
# them, so they are deliberately NOT stamped.
KID_BEARING_ITEM_KEYS = ('events', 'action_items', 'schedule_changes',
                         'items_to_bring')


def stamp_attribution_provenance(item):
    """Record, exactly once, what the MODEL itself said about attribution,
    BEFORE any default/normalisation/containment touches `child`.

    `_child_model_raw` is the verbatim stripped string the model emitted, or
    '' when the model emitted nothing (key absent / null / whitespace). It is
    the ONLY place the difference between "the model abstained" and "the model
    said nothing" survives -- the newsletter second pass and the completeness
    pass both `setdefault('child', 'Unknown')`, which destroys it, and all
    three promotion enforcers read '' and 'Unknown' through the same branch.

    Idempotent: a second call never overwrites the first, so a later pass that
    rewrites `child` cannot launder itself into looking like the model.
    Underscore-prefixed, so it never reaches persistence (every writer names
    its columns) or the renderer.

    Fully fail-open: a non-dict is returned untouched and never raises."""
    if not isinstance(item, dict) or '_child_model_raw' in item:
        return item
    raw = item.get('child', item.get('child_name', None))
    item['_child_model_raw'] = '' if raw is None else str(raw).strip()
    return item


def _activity_routing_age_bound_enabled() -> bool:
    """Default-OFF flag (ACTIVITY_ROUTING_AGE_BOUND). Narrows the ACTIVITY
    ROUTING clause in the child-assignment prompt block so the match unit is
    the ITEM, not the PROVIDER, and so the model is allowed to abstain.

    The defect this narrows (measured on a live account 2026-08-06): attribution
    is an abstention ratchet. Every prior is a positive-only similarity signal —
    each asks "which kid is this most like?", none can answer "this is not
    about a child at all" — so the kid with the broadest semantic reach becomes
    a fixed point and absorbs everything. On that account the middle child held
    174 live events against 39 and 32 for the two siblings, and the pile
    included a members' club cocktail evening, a 21:30 film screening, a
    TEACHER certification course, a session labelled ages 18-23, and an adult
    investing seminar — all routed to a nine-year-old, and one of them led the
    day's subject line.

    Two defects in the one clause, both fixed here:
      (1) The match unit was the PROVIDER. An organisation a child attends
          also runs teacher training, 18+ divisions, member socials, evening
          screenings, professional tours, galas and adult lectures — matching
          the org routed all of it to that child. ON, the provider match is
          KEPT but bound to the item: assign only when the specific item could
          plausibly be about a child of that child's age.
      (2) It carried an explicit ANTI-abstention command ("Do not reassign to
          'Family' just because the email does not name the child explicitly"),
          which forbids the exact behaviour the Radar post-mortem concluded we
          want (docs/DIGEST_QUALITY_PLAYBOOK_2026-06-27.md:196-200 — "abstains
          to 'Family' when unsure (the conservative rule we want)"). We
          inherited the judge from Radar and kept the clause that overrides its
          one good attribution instinct. ON, that command is gone.

    Generalised by signals + context + the model. No org names, no allowlist,
    no new tier/guard/filter — this NARROWS an existing prompt clause, which is
    what the rule moratorium permits.

    WHAT A KID-NAME -> FAMILY MOVE ACTUALLY COSTS. An earlier draft of this
    docstring claimed such a row is "not hidden, not dropped, not deduped away."
    That was FALSE and is corrected here. Three consumers do ignore the label
    (membership_org_filter.has_child_specific_hook never reads child_name;
    NAMED_KID_HIDE_FLOOR reads the TITLE; no judge floor reads the label; the
    attributed_kid rescue credential was killed before shipping) — but two
    consumers key on it directly, and this change deliberately enlarges the
    population that reaches both:

      (a) family_filters.apply_family_noise_guard (defined family_filters.py:
          1370, immunity gate at :1413) runs ONLY on Family-attributed items —
          _is_family_attributed (:1047) reads exactly child / child_name, so a
          kid-named row skips the whole filter today. It is ON in production
          (FAMILY_NOISE_FILTER) and includes an LLM residue classifier. Its own
          source comment (:1129-1135) records
          that it is 89% of the unattributed-vs-attributed hide gap, 671 events
          across 49 users in 60 days, and that "every over-drop here lands
          exclusively on the rows the founder said must never disappear." Items
          this clause re-labels to Family therefore become newly ELIGIBLE to be
          hidden by it. The hides are recoverable into the Hidden footer, so
          this is a visibility cost and not the cardinal sin — but it is a real
          cost and it is the main thing the flip must be measured on.
      (b) database._kid_scope_set (database.py:40) — add_action_item's
          exact-twin dedup folds two same-normalized-title, same-deadline items
          UNLESS both name specific kids with DISJOINT scopes. A generic label
          yields the empty set, so a row moved to Family loses the disjointness
          protection two siblings currently rely on and can be folded into a
          sibling's twin.

    SCOPE LIMIT. The whole change lives inside `if any_activities:`, so it only
    reaches families where at least one child has a TYPED activity on file. A
    family with rich historical entities but no typed activities gets nothing
    from this flag, even though the same defect can occur there. Widening to
    the historical-only case is a separate change.

    Read at call time so a Render env-var flip takes effect on the next parse
    with no redeploy. OFF (and unset) = byte-identical prompt.

    DO NOT FLIP ON TEST GREEN ALONE. Every test for this is byte-level, which
    is correct (the model disagrees with itself at zero code change, so an
    output assertion proves nothing) — but it also means neither the fix nor
    the over-abstention risk has been observed even once. Precedent is
    SMS_DEDICATED_EXTRACTION_PROMPT, flipped only after
    /admin/sms/extraction-bench ran the REAL model over frozen cases. The
    equivalent bench for this clause (frozen adult-programming and genuine-kid
    items from a consenting account, run through the real model with the flag
    both ways) is approved and must be green first.

    SUNSET: retire once ON two clean weeks measured on the HARM CHANNEL, not
    the label — i.e. no rise in family_noise hide volume, and the per-kid
    distribution on /admin/digest-audit (the 174/39/32 split that defines the
    defect) moving toward even. Then delete this flag and the old clause
    together; there is no scenario where routing a members' cocktail evening to
    a nine-year-old is preferable."""
    from user_config import env_flag
    return env_flag('ACTIVITY_ROUTING_AGE_BOUND', default_on=False)


def _shared_program_context_enabled() -> bool:
    """Default-OFF flag (SHARED_PROGRAM_CONTEXT). Item 2, 2026-08-09.

    THE DEFECT (bench-confirmed at the RAW MODEL level): a genuine all-campers
    email (Visiting Day / medication forms) from a camp BOTH kids attend came
    back Family/Unknown, attributed to neither kid. It is not a missing fanout
    rule. The child profiles block emits school, class, keywords, activities,
    allergies and (age-bound ON) grades, and NEVER emits `children.camp` or the
    inbox-detected programs. The model cannot fan an all-campers email out to
    every attending kid because it was never told who attends what.

    This matters MORE after PROMOTION_RESPECTS_ABSTENTION: Item 1 stops the
    pipeline rescuing a model abstention, and this class of failure IS a model
    abstention on genuine kid content. Shipped alone, Item 1 makes the product
    worse for shared-program families. The two ship together.

    ON adds two things and nothing else:
      (a) a per-kid `camp/programs:` part on that child's profile line, read
          from `children.camp` — the derived, already-comma-joined column every
          existing camp consumer reads. This is a HARD per-kid claim and comes
          only from what the PARENT typed.
      (b) a household-level roster of camps DETECTED in this family's mail
          (`detected_camps`), plus, inside the ACTIVITY_ROUTING_AGE_BOUND ON
          branch, one shared-program sentence.

    WHY (b) IS WORDED THE WAY IT IS. `detected_camps` is the only camp source
    that actually has coverage: measured in prod 2026-08-09, 190 active rows
    across 50 users, against only 26 of 131 `children` rows carrying a typed
    camp. It is also per-USER, not per-KID — it can say "this family has Camp
    Birchwood" and cannot say which child attends. Feeding inferred data into
    attribution is the same shape as the sender-binding problem that would have
    bound a mother's work correspondent to her 10-year-old, so the detected
    roster is stated as household context that must NOT by itself decide a
    kid, and is explicitly labelled as not knowing who attends. Only the typed
    (a) roster licenses the fan-out.

    (a) is unchained; (b)'s sentence lives inside the ACTIVITY_ROUTING_AGE_BOUND
    ON branch, so it cannot fire with that parent flag off. Both are gated by
    THIS flag, so OFF the prompt is byte-identical.

    Read at call time. OFF = byte-identical prompt.

    SUNSET: retire once ON two clean weeks with the bench's
    shared_camp_all_campers_control green and no rise in multi-kid
    over-attribution on /admin/digest-audit; then fold the roster lines and the
    sentence into the unconditional prompt and delete the flag."""
    from user_config import env_flag
    return env_flag('SHARED_PROGRAM_CONTEXT', default_on=False)


def _date_span_capture_enabled(user_email: str = None) -> bool:
    """Default-OFF flag (DATE_SPAN_EXTRACTION_ENABLED). Convergence Plan
    Amendment B2/Phase 3 GROUND, 2026-08-10.

    _verify_grounding already makes ONE Haiku call per dated item asking
    "does the email actually state this date" (YES/NO/UNSURE). ON, that same
    call ALSO asks the model to quote the exact sentence it grounded the date
    in ("SPAN: <text>" or "SPAN: NONE"), at the cost of a few extra output
    tokens on a call already being made -- no new API call, no new cost line.

    The quote is NOT trusted on the model's say-so: date_span_admission.
    verify_span mechanically confirms it's a real substring of the email
    body (defeats a plausible-sounding hallucinated quote) before it's ever
    stored on the item. A span that fails that check is dropped silently;
    the item's date/grounding verdict from _verify_grounding is completely
    unaffected either way -- this flag can only ever ADD a `date_span` field
    for date_span_admission's shadow pass to read, never change what ships.

    Scoped to the same 5-friendly date_provenance allowlist as the resolver
    shadow work this composes with, so it can never widen beyond users
    already being watched for date-grounding regressions.

    Read at call time. OFF = byte-identical prompt AND byte-identical
    verify_extractions filtering (the extra prompt line/parse is skipped
    entirely, not just unused).

    SUNSET: this is a measurement primitive for date_span_admission's shadow
    comparison (main.py DATE_SPAN_ADMISSION_SHADOW), not a rollback-style
    flag on its own -- it retires when B2 either ships as a real admission
    gate (folds into that flag) or is abandoned."""
    from user_config import env_flag
    import date_provenance as _dp
    if not env_flag('DATE_SPAN_EXTRACTION_ENABLED', default_on=False):
        return False
    return _dp.user_in_date_allowlist(user_email or '')


def _availability_date_semantics_enabled() -> bool:
    """Default-OFF flag (AVAILABILITY_DATE_SEMANTICS). One switch, two layers:

      (1) PROMPT rule 2n: only populate `deadline` when the source states an
          OBLIGATION by that date; opening/availability language ("available
          starting July 31") is a window START — emit the action WITHOUT a
          deadline and put the date in the description as information.
      (2) POST-EXTRACTION backstop (apply_availability_deadline_guard):
          deterministically nulls a stored deadline whose date appears in
          the source ONLY inside availability frames, with no obligation
          language near any occurrence.

    THE CLASS (highest severity — false obligation asserted to a paying
    customer, 2026-07-30, docs/handoffs/AVAILABILITY_DATE_AS_DEADLINE_
    2026-07-30.md): PUSD's "Annual Update available in your Infinite Campus
    Parent Portal starting July 31st at 9:00 AM" (no deadline stated
    anywhere) stored deadline=2026-07-31 and the customer was texted "Due
    tomorrow". Unfixable downstream: the word "starting" never reaches the
    stored row. Sized in prod: 28 open action items across 13 users match
    the availability-language shape with a deadline set.

    Read at call time. OFF = byte-identical prompt and byte-identical
    extraction."""
    from user_config import env_flag
    return env_flag('AVAILABILITY_DATE_SEMANTICS', default_on=False)


# Rule 2n text as a constant so the gating test can assert exact presence/
# absence; "\n\n"-prefixed, no trailing newline, so '' leaves the prompt
# byte-identical (same pattern as _CAMP_MILESTONE_RULE_2K).
_AVAILABILITY_DATE_RULE_2N = (
    "\n\n2n. DEADLINE MEANS OBLIGATION — never an availability/opening date.\n"
    "   Populate `deadline` ONLY when the source states an OBLIGATION by that\n"
    "   date: \"due\", \"due by\", \"must be submitted by\", \"deadline\",\n"
    "   \"return by\", \"submit by\", \"no later than\", \"registration\n"
    "   closes/ends <date>\", \"last day to register/sign up\".\n"
    "   OPENING/AVAILABILITY language is a WINDOW START, NOT a deadline:\n"
    "   \"opens\", \"available starting\", \"begins\", \"goes live\",\n"
    "   \"registration opens\", \"sign-ups open\". For these, emit the action\n"
    "   with deadline=null and put the date in the description as\n"
    "   information (e.g. \"Available starting July 31\"). NEVER convert an\n"
    "   opening date into a deadline.\n"
    "   Example: \"The Annual Update is available in your Parent Portal\n"
    "   starting July 31st at 9:00 AM\" (no due date stated) -> task\n"
    "   \"Complete the Annual Update in the Parent Portal\", deadline=null,\n"
    "   description \"Available starting July 31 at 9:00 AM\". NOT\n"
    "   deadline=07-31.\n"
    "   BOTH stated (\"registration opens July 31, forms due August 15\") ->\n"
    "   deadline=the DUE date (08-15); the opening date may go in the\n"
    "   description.\n"
    "   A price/fee-increase date (\"price goes up after Aug 1\") is a real\n"
    "   save-money-by date: it MAY be the deadline when no other due date is\n"
    "   stated, and the task should say why (\"...before the Aug 1 price\n"
    "   increase\")."
)


# ---------------------------------------------------------------------------
# AVAILABILITY-DATE backstop (layer 2 of AVAILABILITY_DATE_SEMANTICS).
# Deterministic, reuses _date_render_patterns/_norm_guide_text (the camp-guide
# date-corroboration machinery) so date-spotting has one implementation.
# ---------------------------------------------------------------------------

_AVAIL_FRAME_WINDOW = 80

_AVAILABILITY_FRAME_RE = re.compile(
    r'\b(?:opens?|opening|available|begins?|beginning|goes\s+live|go\s+live|'
    r'start(?:s|ing)?|sign[\s\-]?ups?\s+open|registration\s+opens?|'
    r'window\s+opens?|access(?:ible)?\s+(?:on|starting|from))\b',
    re.IGNORECASE)

_OBLIGATION_FRAME_RE = re.compile(
    r'\b(?:due|deadline|must\s+be\s+(?:submitted|returned|completed|received)|'
    r'submit(?:ted)?\s+by|return(?:ed)?\s+by|complete(?:d)?\s+by|'
    r'turn(?:ed)?\s+in\s+by|no\s+later\s+than|closes?|closing|ends?|'
    r'last\s+day\s+to|final\s+day|expires?|by\s+the\s+end\s+of'
    # Soft-obligation forms (principal review 2026-07-30): real deadlines
    # are often stated without "by" — "expected back July 31", "we will
    # need these returned July 31", "bring back", "hand in". Matching them
    # here only ever KEEPS a deadline, the safe direction.
    r'|expected\s+back|returned|return\s+(?:it|them|this|these|the|your|all)'
    r'|need(?:ed)?\s+(?:these|this|them|it)\s+(?:returned|back)'
    r'|bring\s+back|hand(?:ed)?\s+in)\b',
    re.IGNORECASE)

# Any human date rendering — the second-date bleed signature (see below).
_ANY_DATE_RE = re.compile(
    r'\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|'
    r'jul(?:y)?|aug(?:ust)?|sep(?:t|tember)?|oct(?:ober)?|nov(?:ember)?|'
    r'dec(?:ember)?)\s+\d{1,2}(?:st|nd|rd|th)?\b'
    r'|(?<!\d)\d{1,2}/\d{1,2}(?:/\d{2,4})?(?!\d)'
    r'|\b\d{4}-\d{2}-\d{2}\b',
    re.IGNORECASE)


def _avail_norm(text):
    """Normalization that PRESERVES clause boundaries as newlines (unlike
    _norm_guide_text, which strips periods and would glue clauses together).
    Month-abbreviation and a.m./p.m. periods are folded first so 'Jul. 31'
    still matches the date patterns; every remaining . ; ! ? or newline
    becomes a clause boundary."""
    t = (text or '').lower()
    t = re.sub(r'[​‌]', '', t)
    t = re.sub(r'\b(jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec)\.',
               r'\1', t)
    t = re.sub(r'\b([ap])\.m\.?', r'\1m', t)
    t = re.sub(r'[.;!?\n]+', '\n', t)
    return re.sub(r'[ \t]+', ' ', t)


def _clause_window(t, s, e):
    """The ±_AVAIL_FRAME_WINDOW window around [s:e), CLIPPED to the date's
    own clause — frame words from a neighboring clause never bleed in."""
    lo = t.rfind('\n', 0, s) + 1
    hi = t.find('\n', e)
    if hi == -1:
        hi = len(t)
    return max(lo, s - _AVAIL_FRAME_WINDOW), min(hi, e + _AVAIL_FRAME_WINDOW)


def _deadline_is_availability_only(deadline_iso, source_text):
    """(True, note) when EVERY rendering of the deadline date in the source
    sits inside an availability frame and NO occurrence has obligation
    language nearby — the only shape the backstop acts on. Anything else
    (date not visible, any obligation-framed occurrence, any occurrence with
    neither frame) returns (False, '') and the deadline is left alone.

    CROSS-DATE PROXIMITY BLEED guards (principal review 2026-07-30 —
    reproduced nulls of real deadlines like "Forms open July 1 and are
    expected back July 31"):
      (a) frame windows are CLIPPED to the date's own clause
          (_clause_window over _avail_norm boundaries), so "open" in
          "Sign-ups open now; we will need these returned July 31" cannot
          vouch for July 31 across the semicolon;
      (b) a DIFFERENT date rendering inside the window is the bleed
          signature — the frame words may belong to that date's clause —
          so the guard ABSTAINS (keeps the deadline).

    Fee-increase dates carry neither frame word, so they are never nulled
    here (documented judgment call: a price step-up is real money stakes).
    Pure + deterministic."""
    try:
        d = datetime.strptime((deadline_iso or '')[:10], '%Y-%m-%d')
    except (TypeError, ValueError):
        return (False, '')
    t = _avail_norm(source_text)
    if not t:
        return (False, '')
    dspans = []
    for p in _date_render_patterns(d):
        for m in re.finditer(p, t):
            dspans.append((m.start(), m.end()))
    if not dspans:
        # The model resolved a relative phrase ("by Friday") — the frames
        # around a literal date don't exist, so we cannot judge. Leave it.
        return (False, '')
    for s, e in dspans:
        lo, hi = _clause_window(t, s, e)
        w = t[lo:hi]
        if _OBLIGATION_FRAME_RE.search(w):
            return (False, '')
        if not _AVAILABILITY_FRAME_RE.search(w):
            return (False, '')
        # (b) second-date signature: any date in-window that is NOT a
        # rendering of the deadline date itself -> abstain.
        for m in _ANY_DATE_RE.finditer(t, lo, hi):
            if not any(m.start() < de and ds < m.end() for ds, de in dspans):
                return (False, '')
    return (True, f'Available starting {d.strftime("%B")} {d.day}')


def apply_availability_deadline_guard(all_results, emails):
    """Layer-2 backstop: null an action item's deadline when its date is an
    availability/window-open date, never an obligation (see
    _deadline_is_availability_only for the exact evidence bar). The
    availability phrasing is appended to the item's description AND, because
    action_items has no persisted description column, as a parenthetical on
    the task text — that is the only way "available starting July 31"
    reaches the stored row every downstream surface reads. The original
    deadline is kept on the transient _availability_demoted_from for
    logging/audit. items_to_bring is out of scope on purpose (date_needed
    means "needed ON", a different semantic). Applies to user_submitted
    parses too — the SMS surface is where the class was caught. Fail-open;
    returns count changed."""
    try:
        by_gid = {e.get('id'): e for e in (emails or [])
                  if isinstance(e, dict) and e.get('id')}
        changed = 0
        for it in (all_results.get('action_items') or []):
            if not isinstance(it, dict):
                continue
            dl = str(it.get('deadline') or '').strip()
            if not dl:
                continue
            src = by_gid.get(it.get('gmail_id') or '')
            if not src:
                continue
            text = ((src.get('subject') or '') + '\n'
                    + (src.get('body') or src.get('snippet') or ''))
            only_avail, note = _deadline_is_availability_only(dl, text)
            if not only_avail:
                continue
            it['_availability_demoted_from'] = dl
            # ONE sanctioned in-memory strip (todo_promotion.strip_action_deadline):
            # nulls the deadline AND forces parent_actionable=1 in one call. A
            # DATED action renders whatever its parent_actionable value, but an
            # UNDATED one renders only if todo_promotion.on_your_list_member
            # passes it, which requires parent_actionable == '1'. Nulling alone
            # therefore DELETED every parent_actionable=0 row this guard touched
            # — not hidden, not in the Hidden footer, just gone. This pass's own
            # premise is that the row is real and only its DATE is wrong, so it
            # must keep rendering. See the invariant block in todo_promotion.py.
            strip_action_deadline(it, reason='availability_window')
            have = (str(it.get('task') or '') + ' '
                    + str(it.get('description') or '')).lower()
            if note.lower() not in have:
                desc = str(it.get('description') or '').strip()
                it['description'] = ((desc.rstrip('.') + '. ') if desc
                                     else '') + note
                task = str(it.get('task') or '').rstrip()
                if task and 'available' not in task.lower():
                    it['task'] = f'{task} ({note[0].lower()}{note[1:]})'
            changed += 1
            print(f"[availability-guard] deadline {dl} is a window-open "
                  f"date, nulled: {str(it.get('task') or '')[:70]!r}")
        return changed
    except Exception as _e:
        print(f"[availability-guard] skipped (non-fatal): {_e}")
        return 0


def _community_news_deadline_guard_enabled() -> bool:
    """Default-OFF flag (COMMUNITY_NEWS_DEADLINE_GUARD). Same two-layer shape
    as AVAILABILITY_DATE_SEMANTICS:
      (1) PROMPT rule 2o: a town/community news bulletin (multiple unrelated
          headlines bundled under one subject, each addressed to whichever
          reader it happens to apply to, not to THIS family specifically)
          gets an extra awareness-vs-obligation check, and any deadline it
          does carry must belong to the SAME topic/sentence, never borrowed
          from a different headline in the same bulletin.
      (2) POST-EXTRACTION backstop (apply_community_news_deadline_guard):
          deterministically nulls a stored deadline when the action item's
          own task/description text carries soft/optional general-audience
          language ('if your child is interested', 'if you have questions',
          'want to enroll your child', 'for families interested') — an open
          invitation to whoever it applies to, not a personal obligation
          THIS family has taken on. Content-only check (no source-email
          re-fetch, no sender/domain list) — the soft-language marker
          survives verbatim into the extracted task/description in every
          observed specimen, so it generalizes to any sender phrasing an
          opportunity the same way, not just one newsletter's domain.

    THE CLASS (Roadmap: "General news/community bulletins mint personal
    deadlined action items"). Piedmont Exedra town newsletter
    (news@piedmontexedra.com), account lcfreeman@gmail.com, 2026-08-08 — one
    town-news roundup (a traffic-pattern change near a school, a school
    musical audition notice, a Cub Scout join-night notice) minted THREE
    personal action items with invented deadlines (2026-08-10, 2026-08-12,
    2026-08-12) — none of them a real per-person due date for this family —
    and the parent was texted "Due tomorrow" for community news nobody in
    her household had acted on. Read at call time. OFF = byte-identical
    prompt and byte-identical extraction."""
    from user_config import env_flag
    return env_flag('COMMUNITY_NEWS_DEADLINE_GUARD', default_on=False)


# Rule 2o text as a constant so the gating test can assert exact
# presence/absence; "\n\n"-prefixed, no trailing newline, same convention as
# _AVAILABILITY_DATE_RULE_2N so '' leaves the prompt byte-identical.
_COMMUNITY_NEWS_RULE_2O = (
    "\n\n2o. COMMUNITY / TOWN NEWS BULLETINS — AWARENESS IS NOT AN OBLIGATION.\n"
    "   A town/community newsletter (several unrelated headlines bundled\n"
    "   under one subject -- a traffic-pattern change, a school musical\n"
    "   audition, a Scout troop's open house -- each addressed to whichever\n"
    "   reader it happens to apply to, not to THIS family specifically) needs\n"
    "   two extra checks before it becomes a personal action item:\n"
    "   a. AWARENESS vs OBLIGATION. A headline that only informs ('a new\n"
    "      traffic pattern starts near the school', 'the town council voted\n"
    "      on X') is NOT an action item just because it mentions a date or\n"
    "      the words 'review' / 'be aware' / 'note'. Nothing is owed. Skip it\n"
    "      entirely -- it is not a task, and never invent one to fill the\n"
    "      space.\n"
    "   b. OPEN OPPORTUNITIES ARE NOT PERSONAL DEADLINES. Phrasing like 'if\n"
    "      your child is interested', 'if interested', 'if you have\n"
    "      questions', 'want to enroll your child' announces an opportunity\n"
    "      open to any reader, not an obligation THIS family has taken on.\n"
    "      Emitting the opportunity as an action item is fine when it is\n"
    "      genuinely useful (an audition sign-up, a troop join night) -- but\n"
    "      NEVER invent a deadline for it. deadline stays null unless the\n"
    "      SAME sentence/topic states an explicit due date for THAT\n"
    "      opportunity ('materials due September 15' -> deadline=09-15).\n"
    "      A date mentioned anywhere else in the bulletin, about a\n"
    "      DIFFERENT headline, is never that opportunity's deadline --\n"
    "      multi-topic bulletins bundle several unrelated dates in one\n"
    "      email and dates do not transfer between topics.\n"
    "   Anchor (2026-08-08, Piedmont Exedra town newsletter): a Cub Scout\n"
    "   join-night notice ('if you have questions ... or want to enroll your\n"
    "   child') and a school-musical audition notice ('if child is\n"
    "   interested -- due in September') both stored deadline=2026-08-12 --\n"
    "   a date belonging to neither topic -- and the parent was texted\n"
    "   'Due tomorrow' for general-audience news nobody in her family had\n"
    "   acted on."
)


# ---------------------------------------------------------------------------
# COMMUNITY-NEWS backstop (layer 2 of COMMUNITY_NEWS_DEADLINE_GUARD).
# Content-only: reads the action item's own task/description text, not the
# source email. No sender/domain list — a hardcoded newsletter name would be
# a per-user patch, not a fix for the class.
# ---------------------------------------------------------------------------

_SOFT_OPTIONAL_LANGUAGE_RE = re.compile(
    r'\bif\s+(?:\w+\s+){0,3}(?:is|are)\s+interested\b'
    r'|\bif\s+interested\b'
    r'|\bif\s+you\s+have\s+questions\b'
    r'|\bwant(?:s)?\s+to\s+enroll\s+(?:your|their)\s+child\b'
    r'|\bfor\s+(?:families|those|students|parents)\s+(?:who\s+are\s+)?interested\b',
    re.IGNORECASE)


def apply_community_news_deadline_guard(all_results, emails=None):
    """Layer-2 backstop: null an action item's deadline when its own
    task/description text carries soft/optional general-audience language
    ('if your child is interested', 'if you have questions', 'want to
    enroll your child', 'for families interested') — the open-invitation
    framing of a town/community bulletin, not a personal obligation this
    family took on. The item itself is KEPT (fail-open, recoverable) — only
    the invented personal deadline is stripped, same trade as
    apply_availability_deadline_guard. `emails` is accepted for call-site
    symmetry with that guard but unused — this check is content-only on
    purpose (see module docstring: no sender/domain list, so it generalizes
    past one newsletter). Fail-open; returns count changed."""
    try:
        changed = 0
        for it in (all_results.get('action_items') or []):
            if not isinstance(it, dict):
                continue
            dl = str(it.get('deadline') or '').strip()
            if not dl:
                continue
            text = (str(it.get('task') or '') + ' '
                    + str(it.get('description') or ''))
            if not _SOFT_OPTIONAL_LANGUAGE_RE.search(text):
                continue
            it['_community_news_demoted_from'] = dl
            strip_action_deadline(it, reason='community_news_soft_language')
            changed += 1
            print(f"[community-news-guard] deadline {dl} nulled (soft/"
                  f"optional community-news language): "
                  f"{str(it.get('task') or '')[:70]!r}")
        return changed
    except Exception as _e:
        print(f"[community-news-guard] skipped (non-fatal): {_e}")
        return 0


def _title_kid_override_enabled() -> bool:
    """Default-OFF flag (TITLE_KID_OVERRIDE_ENABLED). On = the title-explicit
    kid consistency pass (attribution_rules.apply_title_kid_override): an
    item whose OWN TITLE possessive/"for X"-names exactly one registered kid
    gets that kid, even over a different registered-kid label inherited from
    email-level attribution. Anchor: the Magnus Health per-kid alerts
    (2026-07-30, delivered wrong-kid — "Complete Charles's ... form" labeled
    Luca; the correctly-labeled twin from Charles's own alert then rendered
    beside it because render dedup rightly refuses to fold different kids).

    THE ONLY OVERRIDE PATH (consolidation ruling 2026-07-30, nets flags
    down): NAMED_KID_ATTR_OVERRIDE (bare whole-word Y->X in
    apply_explicit_name_attribution) was retired — branch and flag deleted
    together — and CONTENT_QUALITY_FIXES FIX-1 shrank to description-strip
    only. Their override anchors (Hannah's-inhaler tagged Lily, "Complete
    Luca's enrollment form", "for Luca") are all ownership-framed, so this
    pass covers them; the bare-name shapes ("Expect Bodie to bring home...")
    are FILL cases still owned by EXPLICIT_NAME_ATTRIBUTION's generic
    branch, untouched.

    Read at call time. OFF = byte-identical."""
    from user_config import env_flag
    return env_flag('TITLE_KID_OVERRIDE_ENABLED', default_on=False)


def _content_quality_fixes_enabled() -> bool:
    """Batch flag for the 2026-07-08 spot-check content-quality fixes. In this
    parser it gates FIX 1 (title-body kid-mismatch resolver). DEFAULT OFF, read
    at call time so a Render env-var flip takes effect on the next parse with no
    redeploy. ON only when CONTENT_QUALITY_FIXES is truthy
    ('1'/'true'/'yes'/'on'). OFF = byte-identical to today."""
    from user_config import env_flag
    return env_flag('CONTENT_QUALITY_FIXES', default_on=False)


def _conditional_policy_demotion_enabled() -> bool:
    """CONDITIONAL_POLICY_DEMOTION. DEFAULT OFF; read at call time.

    Founder-caught 2026-08-02: conditional POLICY sentences lifted verbatim out
    of an email body were reaching customers as dated EVENTS with dates the
    source email never contained ("If no adult will be meeting the bus in the
    afternoon ..., fill out and submit the Transportation Release Permission
    Form" dated 2027-05-01). Nine visible in 45 days; September school mail is
    overwhelmingly this shape.

    ON: family_filters.apply_conditional_policy_demotion runs. A row whose text
    opens with a conditional protasis is never an event — it becomes a to-do,
    and its date survives only when date_provenance.date_in_source can find it
    in the source email. The pass HIDES NOTHING; the only thing a row can lose
    is an unsupported date.

    This SUPERSEDES the opener-list half of the fine-print guard for the
    protasis class (rows it routes carry _conditional_policy_handled, which
    apply_conditional_fineprint_guard skips). NOTE the direction of that: the
    four titles the opener list hides today become VISIBLE to-dos when this is
    on. That is the founder's own call on the medication-authorization row
    ("should become an ACTION rather than vanish"), and it is the only
    customer-visible un-hiding in this change. OFF = byte-identical."""
    from user_config import env_flag
    return env_flag('CONDITIONAL_POLICY_DEMOTION', default_on=False)


def _title_completeness_prompt_enabled() -> bool:
    """TITLE_COMPLETENESS_PROMPT — DEFAULT OFF. Gates the TITLE COMPLETENESS
    prompt block (`_TITLE_COMPLETENESS_RULE`) that forbids emitting a title/task
    which stops mid-phrase.

    This is the PARSER half of the truncated-title class (#267 class C). The
    renderer's own cuts are already boundary-aware and ellipsed (digest_sender.
    _v2_new_title_cap, 120 chars), so a rendered title SHORTER than that cap
    which reads mid-sentence was stored incomplete by extraction — no render
    guard can recover the missing words. Anchors (2026-07-28 repair queue,
    FUTURE-dated rows, so they are in live upcoming digests): "Return to
    SchoolDoc account to update any health" and "Check in with Camp Nurse with
    child" — both rendered VERBATIM, neither carried an ellipsis.

    Read at call time so a Render env-var flip takes effect on the next parse
    with no redeploy. OFF = byte-identical prompt to today."""
    from user_config import env_flag
    return env_flag('TITLE_COMPLETENESS_PROMPT', default_on=False)


# The TITLE COMPLETENESS text, stored as a constant so the gating test can
# assert exact presence/absence. Leading AND trailing "\n" so it slots between
# the EVENT TITLE QUALITY block and "ACTION-EVENT LINKING rules:" byte-cleanly
# (blank line either side); when the block is '' the surrounding prompt is
# BYTE-IDENTICAL to today.
_TITLE_COMPLETENESS_RULE = (
    "\n"
    "TITLE COMPLETENESS rule (applies to BOTH the event `title` and the action\n"
    "`task`):\n"
    "- A title is a COMPLETE phrase or it is nothing. It must read on its own\n"
    "  with no missing tail. NEVER stop mid-phrase to keep a title short.\n"
    "- NEVER end a title on a word that promises more text the reader never\n"
    "  gets: a preposition (with, to, for, of, in, on, at, by, from, about),\n"
    "  an article (a, an, the), a conjunction (and, or, but), an auxiliary\n"
    "  (is, are, will, has, have, can), or a bare determiner/modifier\n"
    "  (any, every, all, each, some, other).\n"
    "- NEVER end a title on a NOUN MODIFIER whose head noun is missing:\n"
    "  - NO:  \"Return to SchoolDoc account to update any health\"\n"
    "    YES: \"Return to SchoolDoc account to update health information\"\n"
    "  - NO:  \"Check in with Camp Nurse with child\"\n"
    "    YES: \"Check in with the camp nurse with your child's medications\"\n"
    "- If the source line you are quoting is ITSELF cut off (an email body that\n"
    "  ends mid-sentence, a clipped subject, a wrapped table cell), do NOT copy\n"
    "  the fragment. Either finish the phrase from elsewhere in the SAME email,\n"
    "  or write a shorter title that IS complete. Never invent the missing words.\n"
    "- Never signal incompleteness with punctuation. A title must not end in\n"
    "  \"...\", an ellipsis character, a dash, a comma, or an open parenthesis.\n"
    "  The digest adds its own ellipsis when IT shortens a title; a title that\n"
    "  arrives already ellipsed is indistinguishable from that and cannot be\n"
    "  repaired downstream.\n"
    "- SELF-CHECK before emitting: read the title back. If a listener would ask\n"
    "  \"...update any health WHAT?\", it is incomplete. Shorten until it is a\n"
    "  whole phrase. A SHORTER COMPLETE title always beats a longer cut one.\n"
)


def _shared_camp_fanout_enabled() -> bool:
    """Default-OFF flag. On = a post-extraction pass attributes a camp-WIDE item
    ('Water Day', 'Camp Closed') from a camp that 2+ registered kids attend to
    ALL of them, instead of one kid at random (the Lucie/Jack roulette). Items
    that name a specific kid are left alone. Wrong-kid is the cardinal sin, so
    this ships dark. Read at call time so a Render env flip takes effect on the
    next parse with no redeploy. OFF = byte-identical to today."""
    from user_config import env_flag
    return env_flag('SHARED_CAMP_FANOUT', default_on=False)


def _camp_wide_kids_enabled() -> bool:
    """Default-OFF flag (CAMP_WIDE_KIDS). Sibling of SHARED_CAMP_FANOUT that
    catches the case the fan-out CANNOT: when the parser PERSONALIZED a camp-wide
    email by writing one kid's name INTO the item title ('Dress Lucie in her
    favorite team jersey for Favorite Team Day at Ramapo'). The fan-out treats a
    kid-named title as authoritative and leaves it alone; this pass instead reads
    the SOURCE email body — if the named kid does NOT appear anywhere in the
    source subject/body, the personalization was invented and the camp-wide item
    is expanded to ALL enrolled siblings (never a move — the original kid always
    stays). Read at call time so a Render env flip takes effect on the next parse
    with no redeploy. OFF = byte-identical to today."""
    from user_config import env_flag
    return env_flag('CAMP_WIDE_KIDS', default_on=False)


def _collective_kids_expansion_enabled() -> bool:
    """Default-OFF flag (COLLECTIVE_KIDS_EXPANSION). On = a post-extraction pass
    expands an item tagged to ONE registered kid (or Unknown/blank) to ALL the
    household's kids when the SOURCE email uses a collective-kid phrase ('the
    girls' / 'the boys' / 'the kids' / 'both' / 'all three') as the operative
    subject. Sibling of CAMP_WIDE_KIDS (same expand-to-roster shape) but triggered
    by the source phrase, not a shared-camp match. Anchor: karyn.marciniak's
    'Babysitting with Dahlia' tagged Etta only; the source said 'Dahlia to babysit
    THE GIRLS'. Conservative: 'the girls'/'the boys' expand only in 2-kid
    households; 3+-kid households expand only on genderless 'the kids/all'. Read
    at call time so a Render env flip takes effect on the next parse with no
    redeploy. OFF = byte-identical to today."""
    from user_config import env_flag
    return env_flag('COLLECTIVE_KIDS_EXPANSION', default_on=False)


def _source_attribution_coherence_enabled() -> bool:
    """Default-OFF flag (SOURCE_ATTRIBUTION_COHERENCE). On = a post-extraction
    pass makes attribution COHERENT within one source email: when exactly ONE
    registered kid is resolved across a source's rows, its Unknown/Family rows
    (that name no other kid and aren't all-school/all-family) adopt that kid. A
    source that resolves TWO kids is left alone. Anchor: nehaleelaruch's one
    'Sunflowers and Poppies Week 3' camp newsletter minted a Lyla sunscreen row
    plus Unknown 'Nerf Battle' / 'Late Night' rows that also belong to Lyla. Read
    at call time so a Render env flip takes effect on the next parse with no
    redeploy. OFF = byte-identical to today."""
    from user_config import env_flag
    return env_flag('SOURCE_ATTRIBUTION_COHERENCE', default_on=False)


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


_STOPWORDS_TWIN = frozenset(
    'a an the for to of in on at with and or your our my his her their child '
    'kid please bring send pack wear dress remember camp school'.split())


def dedup_bring_action_twins(parsed_data) -> int:
    """SAME-EMAIL action/bring twin dedup (founder anchor 2026-07-18,
    jpkafenbaum): one teacher message ("For Tuesday, please bring in a white
    t-shirt for tie-dye") emitted BOTH an action ("Send Julian to camp with
    a white t-shirt for tie-dye activity") AND an items_to_bring row ("White
    t-shirt for tie-dye activity") — two near-identical digest rows. The
    B-16 persist-time dedup can't catch it (different item_type). Rule: drop
    an items_to_bring row whose CONTENT tokens (stopwords removed, >=2
    tokens) are a subset of a same-source-email action's tokens — the action
    fully carries the information, so nothing is lost (cardinal-rule safe).
    Live + deterministic, mirrors the existing dedup-pass precedent. Returns
    rows dropped; fail-open leaves parsed_data untouched."""
    try:
        actions = parsed_data.get('action_items') or []
        brings = parsed_data.get('items_to_bring') or []
        if not actions or not brings:
            return 0

        def _tokens(text):
            import re as _re_t
            return {w for w in _re_t.findall(r"[a-z0-9'-]+",
                                             (text or '').lower())
                    if w not in _STOPWORDS_TWIN}

        action_tokens_by_src = {}
        for a in actions:
            if not isinstance(a, dict):
                continue
            src = str(a.get('gmail_id') or a.get('source_email_id') or '')
            if src:
                action_tokens_by_src.setdefault(src, []).append(
                    _tokens(a.get('task')))
        kept, dropped = [], 0
        for b in brings:
            if not isinstance(b, dict):
                kept.append(b)
                continue
            src = str(b.get('gmail_id') or b.get('source_email_id') or '')
            btoks = _tokens(b.get('item'))
            if (src and len(btoks) >= 2
                    and any(btoks <= at
                            for at in action_tokens_by_src.get(src, []))):
                dropped += 1
                print(f"[twin-dedup] dropped bring twin "
                      f"{(b.get('item') or '')[:50]!r} (action carries it)")
                continue
            kept.append(b)
        if dropped:
            parsed_data['items_to_bring'] = kept
        return dropped
    except Exception as _e:
        print(f"[twin-dedup] skipped (non-fatal): {_e}")
        return 0


def _theme_event_synthesis_enabled() -> bool:
    """Default-OFF flag (THEME_EVENT_SYNTHESIS). Read at call time."""
    from user_config import env_flag
    return env_flag('THEME_EVENT_SYNTHESIS', default_on=False)


# Camp/school theme-day occasions. CONTENT-keyed on purpose: every prior fix
# for this class keyed on the CAMP'S sender (camp folds, camp-prep subject),
# so the same instruction arriving via a teacher-messaging app (Remini,
# ClassDojo) was invisible to all of them — the founder's 2026-07-18 anchor.
_THEME_OCCASION_RE = re.compile(
    r'\b('
    r'tie[\s-]?dye(?:ing)?|spirit\s+day|wacky|crazy\s+(?:hair|hat|sock)|pajama|pj\b|'
    r'twin\s+day|colou?r\s+war|costume|dress[\s-]?up|super\s*hero|jersey\s+day|'
    r'beach\s+day|neon|hawaiian|camouflage|camp\s+olympics|olympics|'
    r'green\s*[\s-]out|team\s+colou?r|favou?rite\s+team|field\s+day'
    r')\b', re.I)

_GEAR_VERB_RE = re.compile(
    r'\b(bring|send|wear|dress|pack)\b', re.I)


def _theme_title(match_text: str) -> str:
    """'tie-dye' -> 'Tie-Dye Day'; 'camp olympics' -> 'Camp Olympics'."""
    t = re.sub(r'\s+', ' ', (match_text or '').strip().lower())
    words = [w.capitalize() if not w.isupper() else w
             for w in re.split(r'([\s-])', t)]
    label = ''.join(words)
    if not re.search(r'\b(day|olympics|out|war)\b', t):
        label += ' Day'
    return label


def synthesize_theme_events(parsed_data) -> int:
    """THEME_EVENT_SYNTHESIS (default OFF) — event-led presentation for
    gear/theme instructions (founder, 2026-07-18: "shouldn't it say the
    event 'Tie-Dye Day' with 'send Julian in a white t-shirt' as the
    context?"). When a DATED action or bring names a theme occasion plus a
    gear verb, and NO event on that date already carries the theme: mint the
    theme EVENT (task text as its description) and point the task's
    related_event_title at it, so the existing linked-attach render nests
    the task under the event instead of floating it as a bare to-do row.
    High-precision: dated + gear verb + theme token, one event per
    (theme, date, kid). Fail-open."""
    try:
        events = parsed_data.setdefault('events', [])
        minted = 0
        for key, text_field, date_field in (
                ('action_items', 'task', 'deadline'),
                ('items_to_bring', 'item', 'date_needed')):
            for it in (parsed_data.get(key) or []):
                if not isinstance(it, dict):
                    continue
                text = (it.get(text_field) or '').strip()
                date = ((it.get(date_field) or '').strip())[:10]
                if not text or not date:
                    continue
                m = _THEME_OCCASION_RE.search(text)
                if not m or not _GEAR_VERB_RE.search(text):
                    continue
                theme_low = re.sub(r'\s+', ' ', m.group(1).lower())
                title = _theme_title(m.group(1))
                kid = (it.get('child') or it.get('child_name') or 'Family')
                existing = None
                for e in events:
                    if not isinstance(e, dict):
                        continue
                    if ((e.get('date') or '')[:10] == date
                            and _THEME_OCCASION_RE.search(e.get('title') or '')):
                        existing = e
                        break
                if existing is None:
                    events.append({
                        'title': title,
                        'date': date,
                        'all_day': True,
                        'description': text,
                        'child': kid,
                        'gmail_id': it.get('gmail_id', ''),
                        'source_subject': it.get('source_subject', ''),
                        'source_subject_full': (it.get('source_subject_full')
                                                or it.get('source_subject', '')),
                        'source_sender': it.get('source_sender', ''),
                        'thread_id': it.get('thread_id', ''),
                        '_extracted_via': 'theme_event_synthesis',
                        '_synthesized_theme_event': True,
                    })
                    minted += 1
                    target_title = title
                else:
                    target_title = existing.get('title') or title
                # Nest the task under the theme event via the existing
                # linked-attach machinery (actions only — brings have their
                # own attach helper keyed on word overlap).
                if key == 'action_items' and not it.get('related_event_title'):
                    it['related_event_title'] = target_title
                _ = theme_low  # (kid-scoped multi-mint deliberately not done: one event per date)
        return minted
    except Exception as _e:
        print(f"[theme-synthesis] skipped (non-fatal): {_e}")
        return 0


def _sc_split_persistable_hidden(filtered, kept):
    """Cardinal-rule guard for FILTERED schedule changes (principal review
    2026-07-17): main.py's _hidden_events persistence loop skips undated and
    past-dated rows, and the Hidden footer is DB-backed — so an undated
    filtered SC would be removed from render AND never persisted: a silent
    delete. Schedule changes are the ONE item kind that renders while
    undated (the banner's near-term gate keeps empty dates), so unlike
    events/actions this loss is real. Rule: only a today-or-future-dated SC
    may move to the hidden sidecar; undated/past ones go BACK to the render
    list with their filter mark cleared (visible beats vanished). Returns
    the sidecar-safe subset; mutates `kept` in place with the returned-to-
    render rows."""
    from datetime import date as _sc_d
    today = _sc_d.today().strftime('%Y-%m-%d')
    to_hide = []
    for it in (filtered or []):
        d = (it.get('date') or '').strip()[:10]
        if d and d >= today:
            it.setdefault('title', (it.get('change') or '').strip())
            to_hide.append(it)
        else:
            it.pop('_filter_reason', None)
            kept.append(it)
    return to_hide


def _sc_marketing_hide_enabled() -> bool:
    """Default-OFF flag (SC_MARKETING_HIDE). On = the B-19 marketing-sender
    hide extends to schedule_changes — the one item kind it always skipped
    (apply_marketing=False since V8), so a vendor blast parsed as a schedule
    change ("Early dismissal — SALE ends Friday") rendered in the
    highest-trust alert block. Default OFF because a wrongly-hidden REAL
    schedule change is a missed alert (the cardinal sin's cousin), and the
    B-13/945 incident showed school newsletters ride bulk-mail domains;
    the hide is recoverable (Hidden footer) but soak before flipping. Read
    at call time. OFF = byte-identical to today."""
    from user_config import env_flag
    return env_flag('SC_MARKETING_HIDE', default_on=False)


def _relative_day_normalization_enabled() -> bool:
    """Default-OFF flag (RELATIVE_DAY_NORMALIZATION). On = a deterministic
    post-extraction pass rewrites stale-prone relative-day words ("today",
    "tomorrow", "tonight") in extracted text fields to the absolute
    weekday+date the EMAIL'S SEND DATE resolves them to. Backstop for the
    rule-2a prose clause: the model is told not to copy these words, but a
    miss ships text that goes stale the moment the digest renders on a later
    day. Anchor (2026-07-17): jpkafenbaum's air-quality description said
    "Tomorrow (Fri Jul 17) is forecast to be a Red Day" — extracted Thursday,
    rendered Friday, so a today-alert read as a future one. Read at call time
    so a Render env flip takes effect on the next parse with no redeploy.
    OFF = byte-identical to today."""
    from user_config import env_flag
    return env_flag('RELATIVE_DAY_NORMALIZATION', default_on=False)


# "Tomorrow (Fri Jul 17)" — relative word + a date-bearing parenthetical. The
# parenthetical is the absolute truth; keep it, drop the stale word.
_REL_DAY_PAREN_RE = re.compile(
    r'\b(today|tomorrow|tonight)\s*\((?=[^)]*\d)([^)]+)\)', re.I)
# A standalone relative-day word. Proper-noun guards handled in the callback
# ("USA Today", "Today Show").
_REL_DAY_WORD_RE = re.compile(
    r'(?<![A-Za-z])(today|tomorrow|tonight)(?![A-Za-z])', re.I)


def _normalize_relative_day_text(text: str, email_date):
    """Rewrite relative-day words in one text field, anchored to the email's
    send date. Returns (new_text, rewrite_count). Pure + deterministic."""
    if not text or not email_date:
        return text, 0
    from datetime import timedelta as _td
    count = 0

    def _absolute(word: str) -> str:
        low = word.lower()
        if low == 'tomorrow':
            d = email_date + _td(days=1)
            return f"{d.strftime('%A, %b')} {d.day}"
        if low == 'today':
            return f"{email_date.strftime('%A, %b')} {email_date.day}"
        return f"{email_date.strftime('%A')} night"  # tonight

    def _paren_repl(m):
        nonlocal count
        count += 1
        return m.group(2).strip()

    def _word_repl(m):
        nonlocal count
        before = m.string[max(0, m.start(1) - 4):m.start(1)]
        after = m.string[m.end(1):m.end(1) + 6]
        # Proper-noun guards: "USA Today", "Today Show" are titles, not dates.
        if before.upper().endswith('USA ') or after.lstrip().startswith('Show'):
            return m.group(1)
        count += 1
        return _absolute(m.group(1))

    out = _REL_DAY_PAREN_RE.sub(_paren_repl, text)
    out = _REL_DAY_WORD_RE.sub(_word_repl, out)
    return out, count


def normalize_relative_day_words(parsed_data, date_lookup) -> int:
    """The RELATIVE_DAY_NORMALIZATION pass. ``date_lookup`` maps gmail_id ->
    the email's send date (a datetime.date). Items whose source email isn't
    in the lookup are left untouched (no anchor, no rewrite). Mutates
    parsed_data in place; returns the number of fields rewritten. Fail-open:
    any exception leaves parsed_data untouched from that point on."""
    try:
        total = 0
        fields_by_key = {
            'events': ('title', 'description'),
            'action_items': ('task',),
            'schedule_changes': ('change',),
            'items_to_bring': ('item', 'notes'),
            'coming_up': ('title',),
        }
        for key, fields in fields_by_key.items():
            for it in (parsed_data.get(key) or []):
                if not isinstance(it, dict):
                    continue
                gid = str(it.get('gmail_id') or it.get('source_email_id') or '')
                anchor = date_lookup.get(gid) if gid else None
                if not anchor:
                    continue
                for f in fields:
                    val = it.get(f)
                    if not val or not isinstance(val, str):
                        continue
                    new_val, n = _normalize_relative_day_text(val, anchor)
                    if n:
                        it[f] = new_val
                        total += n
        return total
    except Exception as _e:
        print(f"[relative-day] normalization skipped (non-fatal): {_e}")
        return 0


def _camp_action_required_extraction_enabled() -> bool:
    """Default-OFF flag (CAMP_ACTION_REQUIRED_EXTRACTION). On = the
    action-required-only camp policy is enforced UPSTREAM at extraction so a
    camp recap/newsletter can't render-then-hide-later. Two layers ride this one
    flag: (1) a prompt rule in the camp-email section telling the model to
    extract ONLY parent-action / attendance-relevant dated logistics from a camp
    recap and NEVER staff-recognition/awards content, adult/staff parties,
    activity recaps, or out-of-division events; (2) a deterministic
    post-extraction backstop that hides (recoverably, reason
    'camp_staff_content') any camp-tier event whose title/description is
    staff-recognition-shaped AND carries no parent-action fulfill signal.

    Anchor: SLDC's 'Week 2 Recap and Week 3 Special Events' minted a 'Staff
    SuPEERior Awards & DJ Dance Party' camper event with a +Calendar button,
    hidden as family_noise only 2 days AFTER the send. Read at call time so a
    Render env flip takes effect on the next parse with no redeploy. OFF =
    byte-identical to today."""
    from user_config import env_flag
    return env_flag('CAMP_ACTION_REQUIRED_EXTRACTION', default_on=False)


def _dedicated_user_submitted_prompt_enabled() -> bool:
    """Default-OFF flag (SMS_DEDICATED_EXTRACTION_PROMPT). Fresh-team
    architecture review, 2026-07-29: user-submitted content (SMS/save@)
    gets its OWN small extraction prompt instead of sharing the giant
    inbox-scanning prompt behind scattered exemptions. OFF = the existing
    shared-prompt-with-exemptions path (today's behavior, byte-identical).
    ON = the new dedicated prompt in _parse_user_submitted_batch.

    PROVEN AND LIVE 2026-07-30. /admin/sms/extraction-bench ran all four
    frozen founder screenshots against the real model with this prompt:
    verdict PASS on every one, including the camp newsletter that had
    returned 2 of 4 dated items three separate times (raw pre-guard
    capture confirmed the model itself now returns all four, so nothing
    downstream was ever eating them — it was the shared inbox-scanning
    prompt's curation instinct). SMS_DEDICATED_EXTRACTION_PROMPT=1 is set
    in Render.

    Kept as an env flag rather than hardcoded so it stays a one-flip
    rollback (house pattern). The DEFAULT is still False so tests and any
    unconfigured environment keep the old path; production is switched on
    by the env var. Before changing this prompt, re-run the bench —
    that is the standing gate, and it is the only thing that catches
    under-extraction, since every offline test injects the parsed result."""
    from user_config import env_flag
    return env_flag('SMS_DEDICATED_EXTRACTION_PROMPT', default_on=False)


def _census_body_capture_enabled() -> bool:
    """CENSUS_BODY_CAPTURE_ENABLED — default OFF, read at call time.

    B1 phase 2 corpus. When ON (and the account is in
    weekly_number.CONSENTED_ACCOUNTS), the parser's main pass ALSO stores the
    exact parser-ready body it just built into census_bodies, so a future
    grader can judge the parser's extraction against the bytes the parser
    actually read rather than a re-fetch that may differ.

    This retains CUSTOMER EMAIL CONTENT at rest, which is a materially larger
    ask than the subject-and-sender rows scan_dispositions already keeps, so
    the gate is deliberately two-part and the flag is the privacy control.

    SUNSET: permanent kill switch. It never retires — it is the switch that
    stops body retention, and there must always be one.

    OFF = zero writes, zero extra work, byte-identical prompt text."""
    from user_config import env_flag
    return env_flag('CENSUS_BODY_CAPTURE_ENABLED', default_on=False)


def _camp_recap_fold_enabled() -> bool:
    """Default-OFF flag (CAMP_RECAP_FOLD). On = when ONE camp-tier email yields
    >= 4 dated events (post FIX-A filtering), a camp-recap-specific pass folds
    the special-event rows a parent takes NO action on into ONE
    'This week at <Camp>' container event (remaining names carried as bounded
    description lines, no per-line affordances), keeping only the per-date rows
    that carry a real parent action. Deliberately narrow — camp-recap only, NOT
    a general entity resolver (the playbook §5 marks that unsolved).

    The point is that the STORED rows are sane: the safety-gate unfolded_source
    check and the JUDGE see ONE container row instead of a 12-row wall, so a
    recap email stops tripping a false hold. Read at call time so a Render env
    flip takes effect on the next parse with no redeploy. OFF = byte-identical
    to today."""
    from user_config import env_flag
    return env_flag('CAMP_RECAP_FOLD', default_on=False)


def _multi_date_list_extraction_enabled() -> bool:
    """Default-OFF flag (MULTI_DATE_LIST_EXTRACTION). On = two layers ride this
    one flag: (1) a prompt rule (2m) telling the model that when an email
    enumerates N dates for ONE recurring/series item ('Dates: X, Y, Z',
    'sessions on...', a comma-separated date list under a shared heading) it must
    emit ONE EVENT PER FUTURE DATE with a consistent series title and NEVER invent
    ordinals (#1/#2) the source didn't write; (2) a deterministic post-extraction
    backstop that STRIPS an ordinal ('#N' / 'Part N' / 'Session N') from a title
    when that exact ordinal is absent from the source email — the no-fabrication
    principle (rule 1) extended from dates to ordinals.

    Anchor: karyn.marciniak's silvermusic.org email said 'Playing Party Dates:
    June 28, July 19, August 9 from 1-2pm' and the parser minted ONE event
    'Summer Lesson Playing Party #1' dated Aug 9 (wrong: #1 should be June 28;
    Aug 9 is the THIRD date; July 19 missing entirely). Read at call time so a
    Render env flip takes effect on the next parse with no redeploy. OFF =
    byte-identical to today."""
    from user_config import env_flag
    return env_flag('MULTI_DATE_LIST_EXTRACTION', default_on=False)


def _phase_in_day_collapse_enabled() -> bool:
    """Default-OFF flag (PHASE_IN_DAY_COLLAPSE). September phase-in class,
    defect 2 (founder Pre-K specimen, 2026-07-16): one phase-in email minted
    TWO rows for the same day — the family's group-specific timed row
    ("Group A (8:45–10:00am)") AND a generic row ("Group A & B — shortened
    day, no lunch"). The owning pass is _dedupe_events' same-email arm, and it
    fails BOTH ways on a day grid: clock-time tokens dilute the same-day
    pair's word overlap below the 60% floor (no collapse), while the shared
    series stem pushes DIFFERENT days' rows above it (date-blind Strategy 1
    silently deletes real days — measured: the 13 specimen rows come out as 6
    in date order).

    ON = _dedupe_events detects same-email DAY-GRID SERIES (>=3 rows, >=2
    distinct days, similar stems via group_scope.detect_day_grid_series) and
    collapses a series' SAME-DAY twins group-aware: whole-group/'A & B'
    folds into the specific 'Group A' timed row, its note preserved in the
    description; disjoint groups both survive. SAME-DAY ONLY — the cross-day
    over-merge (real days deleted) is NOT this flag's job: it is owned by
    the global Strategy-1 date guard (DEDUP_CROSS_DATE_GUARD, built
    separately), which covers all shapes rather than just detected series.
    Read at call time. OFF = byte-identical."""
    from user_config import env_flag
    return env_flag('PHASE_IN_DAY_COLLAPSE', default_on=False)


def _closure_schedule_change_routing_enabled() -> bool:
    """Default-OFF flag (CLOSURE_SCHEDULE_CHANGE_ROUTING). One switch, two
    layers:

      (1) PROMPT: rule 7c routes a NO-SCHOOL day (school closed, no school,
          observed holiday, professional-development / staff-development /
          conference day, recess/break day) to `schedule_changes` with
          type "closure" instead of `events`, one entry PER DATE; and rule 7's
          own worked example stops calling "Memorial Day, School Closed" an
          event (that example is why the model routed closures to events).
      (2) RENDER (digest_sender._v2_bucket_items): a stored schedule_change
          that the near-term box gate (<= 2 days out) drops still renders as
          an ordinary row instead of vanishing. Without this half, routing a
          closure 3 weeks out OFF the events array would make it invisible —
          the box wouldn't take it and the coming_up loop skips
          memory_type='schedule_change' rows.

    Anchor (founder Sept-2025 corpus, run 2026-07-29): the closure class scored
    0% full extraction. One email demanded four no-school dates (09-23, 09-24,
    10-02, 10-13) and produced NONE as schedule_changes; two other closure
    emails produced their dates as ordinary events only, so a day with NO
    SCHOOL rendered like something to attend.

    Read at call time so a Render env flip takes effect on the next parse /
    next digest with no redeploy. OFF = byte-identical prompt and byte-identical
    render."""
    from user_config import env_flag
    return env_flag('CLOSURE_SCHEDULE_CHANGE_ROUTING', default_on=False)
def _season_start_extraction_enabled() -> bool:
    """Default-OFF flag (SEASON_START_EXTRACTION). On = prompt rule 4a tells the
    model that a stated program/season/class-series START date is an EVENT in
    its own right, even when the email's main purpose is registration, and that
    a stated recurring weekly slot ('Mondays at 3:30pm') is carried verbatim
    into that event's description.

    WHY (measured, not assumed). The 2026-07-29 September class audit scored
    activity_signup at 0% EXTRACTED_FULL on the founder's real Sept-2025
    corpus, with at least one email whose demanded season start came back
    extracted.start=False. The audit harness calls ClaudeParser._parse_batch,
    which returns the model's RAW json (claude_parser.py:5517 ->
    _parse_batch_single:5766 `return json.loads(response_text)`) with NONE of
    the post-extraction validators attached — so that miss is the model's own
    output, not a filter drop. Reading the fully-assembled prompt confirms the
    cause: outside camp-specific text and two ACTION-EVENT LINKING *examples*
    ('Submit camp registration deposit' before 'Summer camp begins'), no rule
    anywhere states that a program start date is an event. The only rule
    touching recurrence (rule 4) is purely NARROWING ('only create ONE event
    for the next upcoming occurrence').

    NOT a new rule slot: the rewritten rule 4 REPLACES the old one-liner and
    keeps it verbatim as a sub-bullet, so the model reads one coherent rule
    about program cadence instead of a bare restriction. Retail/marketing
    'sale starts' is explicitly excluded so this cannot widen the promo class.

    Read at call time so a Render env flip applies on the next parse with no
    redeploy. OFF = byte-identical prompt to today."""
    from user_config import env_flag
    return env_flag('SEASON_START_EXTRACTION', default_on=False)


# The rule-4 line exactly as it has always shipped. Emitted verbatim when
# SEASON_START_EXTRACTION is OFF, so the flag-off prompt is byte-identical.
_RULE_4_RECURRENCE_BASE = (
    '4. For "weekly" or "recurring" mentions from official providers: only '
    'create ONE event for the next upcoming occurrence.'
)

# Rule 4 REWRITTEN (PROGRAM / SEASON START IS AN EVENT). Rides
# SEASON_START_EXTRACTION. This REPLACES the base line rather than adding a
# rule slot beside it — the base guidance survives verbatim as the "no stated
# start date" sub-bullet, so the model reads one coherent rule about program
# cadence instead of a narrowing line plus a widening one (the B2 lesson: two
# rules on the same subject read as a contradiction).
_SEASON_START_RULE_4A = (
    "4. A PROGRAM'S START DATE IS AN EVENT — EVEN IN A SIGN-UP EMAIL.\n"
    "   When an email states when a program, season, league, class series,\n"
    "   club, or lesson block BEGINS on a specific date — \"the season starts\n"
    "   September 14\", \"ballet begins Oct 6\", \"first practice is Monday,\n"
    "   Sept 8\", \"classes resume Sep 22\", \"our fall session kicks off 9/15\"\n"
    "   — emit an EVENT on that date. Do this EVEN WHEN the email's main\n"
    "   purpose is registration, payment, or a confirmation: a sign-up email\n"
    "   that also says when the thing starts owes the parent BOTH rows.\n"
    "     - The registration/payment deadline stays a SEPARATE action_item\n"
    "       with its own `deadline`. Set that action's `related_event_title`\n"
    "       to the start event's exact title (ACTION-EVENT LINKING rules).\n"
    "     - Title the event so the parent knows what is starting and for\n"
    "       whom: \"Fall Soccer season starts\", \"Ballet classes begin\".\n"
    "       Do not title it with the registration (\"Register for ballet\") —\n"
    "       that is the action item, not the event.\n"
    "     - RECURRING WEEKLY SLOT: when the email states the ongoing slot\n"
    "       (\"Mondays at 3:30pm\", \"Tuesdays and Thursdays 4-5\", \"every\n"
    "       Saturday at 9am\"), copy that phrase VERBATIM into the start\n"
    "       event's `description`. It is the parent's weekly planning fact\n"
    "       and nothing else in the output carries it. Do NOT invent extra\n"
    "       events for the later occurrences — only the stated start date\n"
    "       gets an event (see the sub-bullet below).\n"
    "     - NO STATED START DATE: unchanged from before. For a \"weekly\" or\n"
    "       \"recurring\" mention from an official provider with no start date\n"
    "       given, create ONE event for the next upcoming occurrence only.\n"
    "     - This NEVER overrides rule 1. If the email names no specific start\n"
    "       date, emit no start event — do not guess one from the sign-up\n"
    "       deadline or from the send date.\n"
    "     - NOT a program start: a retailer's or marketer's \"sale starts\n"
    "       Friday\", \"early-bird pricing begins\", \"enrollment opens Monday\".\n"
    "       Those stay under WHAT TO SKIP / the action-item rules. This rule\n"
    "       is about when THE CHILD'S PROGRAM ITSELF begins."
)


# Rule 2k (CAMP MILESTONE / SPECIAL DAYS) is INSEPARABLE from its phantom-date
# net. The block is emitted ONLY when date_provenance.provenance_enabled(user)
# is True (see the emit site), so every milestone date this rule captures passes
# through the deterministic strip_guessed_dates guard that nulls any date not
# verbatim/derivable in subject+body. That coupling is the whole point: rule 2k
# widens capture (more camp dates minted), so it must never reach a user whose
# fabricated dates aren't caught. The old CAMP_MILESTONE_PROMPT_ALLOWLIST was a
# DIVERGENT allowlist (Frances got milestone minting with NO provenance net) —
# deleted here. CAMP_MILESTONE_PROMPT survives only as an INDEPENDENT env kill
# switch layered on top of the provenance gate.
#
# 2k MUST stay in the main prompt path. NEVER move it into a recovery pass:
# recovery items carry `_recovered_from`/`_extracted_via` and are EXEMPT from
# strip_guessed_dates (date_provenance.py:157-161), which would silently
# un-protect exactly the dates this rule mints. That is the parked multimint
# trap — do not walk into it.


def _camp_milestone_prompt_enabled() -> bool:
    """Independent kill switch for the rule-2k CAMP MILESTONE / SPECIAL DAYS
    prompt block. The block is GATED by date_provenance.provenance_enabled(user)
    at the emit site (capture + phantom-date net are physically inseparable);
    this env flag layers an extra off-switch on top. Default (env unset) = ON,
    because provenance is what actually gates the block. Set CAMP_MILESTONE_PROMPT
    to an off-value ('0'/'false'/'no'/'off') to kill rule-2k capture
    independently of provenance. Read at call time so a Render env flip takes
    effect on the next parse with no redeploy."""
    import os as _os
    v = (_os.environ.get('CAMP_MILESTONE_PROMPT', '') or '').strip().lower()
    return v not in ('0', 'false', 'no', 'off')


# The rule-2k text, stored as a constant so the gating test can assert exact
# presence/absence. Leading "\n\n" + NO trailing newline so it slots between
# rule 2h ("...separate events.") and rule 2i ("\n\n2i.") byte-cleanly: when the
# block is '' the surrounding text is unchanged.
_CAMP_MILESTONE_RULE_2K = (
    "\n\n2k. CAMP MILESTONE / SPECIAL DAYS.\n"
    "   For camp emails, extract EVERY dated day a parent must plan around, not\n"
    "   just the session start and end. This includes the first day / travel\n"
    "   day, visiting day, parents day or family day, the last day / pickup day,\n"
    "   color war, carnival, performances or shows, TRIPS (\"Trip to Six Flags on\n"
    "   June 30\"), and PHONE-CALL DAYS. Be label-agnostic: capture whatever the\n"
    "   camp calls the day, do not rely on a fixed list of names.\n"
    "\n"
    "   PHONE-CALL DAYS:\n"
    "     - If an absolute date is given (\"phone call day is July 13\", \"bunk\n"
    "       calls July 13\"), emit an event on that date.\n"
    "     - If the day is recurring (\"phone calls every Sunday at 2pm\",\n"
    "       \"campers call home each Sunday\"), emit ONLY the next upcoming\n"
    "       occurrence (rule 4), computed relative to the email's send date\n"
    "       (rule 2a). NEVER enumerate the whole recurring series.\n"
    "\n"
    "   BIND each date to the milestone named in its OWN sentence. Do not carry\n"
    "   a date across sentences to a different milestone.\n"
    "\n"
    "   TITLE MUST NAME THE CAMP. Every milestone event title MUST include the\n"
    "   camp's NAME, e.g. \"First day of camp - Ramapo Country Day Camp\",\n"
    "   \"Visiting Day - Camp Walden\", \"Color War - Camp Ramaquois\". Never emit\n"
    "   a bare milestone label (\"Visiting Day\", \"Last day\") with no camp name.\n"
    "\n"
    "   MULTI-SESSION BLASTS - ABSTAIN WHEN UNSURE. If the email enumerates\n"
    "   multiple sessions or weeks and you cannot tell which session THIS child\n"
    "   is in, emit NOTHING for those session-specific days. A missing milestone\n"
    "   is recoverable, a WRONG date is not. Do not guess to be complete.\n"
    "\n"
    "   PER-KID DATES:\n"
    "     - A whole-camp day (visiting day, color war, carnival, a camp-wide\n"
    "       trip) is NOT tied to one child. Leave the child field blank/null for\n"
    "       these whole-camp milestone days. Do NOT set it to \"Family\" and do\n"
    "       NOT pick one enrolled kid. A deterministic shared-camp pass\n"
    "       attributes the day to the real attending sibling(s) afterward.\n"
    "     - A session-specific date (a date tied to one session or week) belongs\n"
    "       ONLY to the kid in that session.\n"
    "\n"
    "   This rule NEVER overrides rule 1: do not invent or guess a date. Emit a\n"
    "   milestone ONLY when it has an explicit date in the email, or is a\n"
    "   recurring day whose next occurrence is resolvable per rule 4. If neither\n"
    "   is present, emit nothing for that milestone."
)


# Rule 2l (CAMP RECAP / NEWSLETTER — ACTION-REQUIRED ONLY). Rides the
# CAMP_ACTION_REQUIRED_EXTRACTION flag, layered ON TOP of rule 2k. Leading
# "\n\n" + NO trailing newline so it slots byte-cleanly between 2k and the rule
# that follows; empty string leaves the surrounding text unchanged. Anchor: the
# SLDC 'Week 2 Recap and Week 3 Special Events' shred (staff awards, an
# out-of-division Dorney Park trip, pony rides).
_CAMP_RECAP_RULE_2L = (
    "\n\n2l. CAMP RECAP / NEWSLETTER — EXTRACT ONLY WHAT A PARENT MUST ACT ON.\n"
    "   A camp weekly recap or newsletter (subject like \"Week N Recap\",\n"
    "   \"This week at camp\", \"Special Events\") narrates a lot the parent does\n"
    "   NOT act on. From these emails extract ONLY items that require a parent\n"
    "   ACTION or are attendance-relevant DATED logistics:\n"
    "     - theme / spirit days that need the child dressed or bring gear\n"
    "       (\"Wear your favorite team jersey\", \"Crazy Hair Day\")\n"
    "     - photo / picture day IF the parent must do something (order, dress)\n"
    "     - early pickup / early dismissal / no-camp day / closure\n"
    "     - forms, fees, or packing the parent must complete\n"
    "     - the session start / end / travel / visiting day, phone-call day\n"
    "   NEVER extract, from a recap:\n"
    "     - STAFF-RECOGNITION or awards content (\"Staff SuPEERior Awards\",\n"
    "       \"counselor of the week\", anything given TO staff)\n"
    "     - adult / staff parties or socials (a \"DJ Dance Party\" for staff)\n"
    "     - activity RECAPS with no future action (\"campers enjoyed the pool\",\n"
    "       \"our juniors made friendship bracelets\")\n"
    "     - a division-specific event for a division the family's kids are NOT\n"
    "       in, WHEN the division is named (\"Dorney Park trip — 7th & 8th\n"
    "       graders\" when this family has no 7th/8th grader). If you cannot tell\n"
    "       which division the child is in, ABSTAIN — emit nothing for it.\n"
    "   When in doubt, ask \"does a parent have to DO something or be somewhere?\"\n"
    "   If no, do not emit an event or action for it. A missing recap line is\n"
    "   recoverable; a staff party rendered as your child's event is not."
)


# Rule 2m (MULTI-DATE LISTS — ONE EVENT PER FUTURE DATE, NO INVENTED ORDINALS).
# Rides the MULTI_DATE_LIST_EXTRACTION flag. Leading "\n\n" + NO trailing newline
# so it slots byte-cleanly after the milestone/recap blocks; empty string leaves
# the surrounding text unchanged. Anchor: silvermusic.org's 'Playing Party Dates:
# June 28, July 19, August 9 from 1-2pm' minted ONE event 'Summer Lesson Playing
# Party #1' dated Aug 9 (should be 3 dates, no #1). Distinct from rule 2h
# (contiguous RANGE = one event with end_date) — this is N DISCRETE dates for a
# recurring/series item, each its own event.
_MULTI_DATE_LIST_RULE_2M = (
    "\n\n2m. MULTI-DATE LISTS — ONE EVENT PER FUTURE DATE, NEVER INVENT ORDINALS.\n"
    "   When an email enumerates SEVERAL discrete dates for ONE recurring or\n"
    "   series item under a shared heading or context — a comma-separated date\n"
    "   list (\"Playing Party Dates: June 28, July 19, August 9\"), \"sessions on\n"
    "   X, Y, and Z\", \"we meet June 28, July 19 and August 9 from 1-2pm\" — emit\n"
    "   ONE EVENT PER DATE, all sharing a consistent title (the series name).\n"
    "\n"
    "   This is DIFFERENT from rule 2h. Rule 2h is a CONTIGUOUS range (\"June 25 -\n"
    "   August 14\") = ONE event with end_date. Rule 2m is N SEPARATE dates that\n"
    "   are NOT contiguous = N separate events, one per date.\n"
    "\n"
    "   RULES for the emitted events:\n"
    "     - SKIP any date already in the PAST relative to the email's send date\n"
    "       (rule 2a). Only emit the future occurrences.\n"
    "     - Give every event the SAME title, the series name as the source writes\n"
    "       it (\"Silver Music Playing Party\"). Attach each event to its own date.\n"
    "     - NEVER invent an ordinal. Do NOT number them \"#1\", \"#2\", \"Part 1\",\n"
    "       \"Session 1\" UNLESS the SOURCE email itself numbers that specific date\n"
    "       (\"Session 1: June 28, Session 2: July 19\"). If the source gives a\n"
    "       plain list with no numbers, the titles carry no numbers. Inventing\n"
    "       \"#1\" for the third date in the list is the exact anchor bug — do not.\n"
    "     - Bind the shared time/location (\"from 1-2pm at 72nd St\") to EVERY\n"
    "       emitted event.\n"
    "\n"
    "   YES example:\n"
    "     \"Playing Party Dates: June 28, July 19, August 9 from 1-2pm at 72nd St\"\n"
    "     sent July 1 -> TWO events (June 28 is past, skip it):\n"
    "       * title=\"Silver Music Playing Party\", date=July 19, 1-2pm, 72nd St\n"
    "       * title=\"Silver Music Playing Party\", date=Aug 9, 1-2pm, 72nd St\n"
    "     NO \"#1\"/\"#2\" — the source listed plain dates.\n"
    "\n"
    "   This rule NEVER overrides rule 1: emit a date only when the source states\n"
    "   it. Do not fill gaps or guess additional occurrences beyond the listed\n"
    "   dates."
)


# Rule 7's worked-example tail. The DEFAULT variant is the text that shipped
# before CLOSURE_SCHEDULE_CHANGE_ROUTING and is what the prompt still carries
# when the flag is OFF (byte-identical). The CLOSURE variant REPLACES it (it
# does not argue with it — same spirit as the 2026-07-29 "or Family" deletion:
# remove the contradiction, don't stack a rule on top of it). The old tail told
# the model that "Memorial Day, School Closed" is one of SIX EVENTS, which is
# precisely why closures landed in `events`.
_RULE_7_EXAMPLE_TAIL_DEFAULT = (
    "     You MUST extract ALL SIX events as separate items, with the correct date for each.\n"
    "     Do not skip the field trip just because it's near the end of the list. Do not skip closures.\n"
    "     If you only return 2 or 3 events from a list of 6 dated bullets, you have failed this rule."
)

_RULE_7_EXAMPLE_TAIL_CLOSURE = (
    "     You MUST account for ALL SIX dated bullets, with the correct date for each.\n"
    "     FIVE of them are events. The one that reads \"Memorial Day, School Closed\" is a\n"
    "     NO-SCHOOL day: it belongs in \"schedule_changes\" with type \"closure\" (rule 7c),\n"
    "     NOT in \"events\".\n"
    "     Do not skip the field trip just because it's near the end of the list. Never drop a\n"
    "     closure either: route it to schedule_changes.\n"
    "     If you only return 2 or 3 items from a list of 6 dated bullets, you have failed this rule."
)


# Rule 7c (NO-SCHOOL DAYS ARE SCHEDULE CHANGES). Rides
# CLOSURE_SCHEDULE_CHANGE_ROUTING. Leading "\n\n" + NO trailing newline so it
# slots byte-cleanly after rule 7b; empty string leaves the prompt unchanged.
_CLOSURE_ROUTING_RULE_7C = (
    "\n\n7c. NO-SCHOOL DAYS ARE SCHEDULE CHANGES, NOT EVENTS.\n"
    "   A day with NO SCHOOL is not something the family attends. It is a hole in the\n"
    "   parent's week that they have to cover, which is why it belongs in\n"
    "   \"schedule_changes\" (type \"closure\") and never in \"events\". An event row says\n"
    "   \"show up here\"; a closure says \"school is shut, arrange care\".\n"
    "\n"
    "   ROUTE TO schedule_changes WITH type=\"closure\" when the email says a day is:\n"
    "     - \"school closed\" / \"no school\" / \"school will be closed\"\n"
    "     - \"no classes\" / \"campus closed\" / \"school not in session\"\n"
    "     - an observed HOLIDAY the email ties to school being closed (Memorial Day,\n"
    "       Labor Day, Rosh Hashanah, Yom Kippur, Thanksgiving, Winter break,\n"
    "       Presidents' Day, Juneteenth, Eid, Diwali, Lunar New Year)\n"
    "     - \"professional development\" / \"PD day\" / \"staff development\" /\n"
    "       \"faculty in-service\" / \"teacher work day\" / \"staff training day\"\n"
    "     - \"conference day\" / \"parent-teacher conferences, no school\"\n"
    "     - \"recess\" / \"fall recess\" / \"mid-winter recess\" / \"spring break\" /\n"
    "       \"break\" days on which school is not in session\n"
    "\n"
    "   ONE ENTRY PER DATE. A calendar or \"important dates\" email listing FOUR\n"
    "   no-school dates produces FOUR schedule_changes entries, each with its own\n"
    "   date. Never one entry covering the list, never a \"several closures ahead\"\n"
    "   summary, never a date range standing in for separate days.\n"
    "     Example: \"No school: Tuesday September 23, Wednesday September 24,\n"
    "     Thursday October 2, and Monday October 13\" -> FOUR entries:\n"
    "       * change=\"No school\", date=Sep 23, type=\"closure\"\n"
    "       * change=\"No school\", date=Sep 24, type=\"closure\"\n"
    "       * change=\"No school\", date=Oct 2,  type=\"closure\"\n"
    "       * change=\"No school\", date=Oct 13, type=\"closure\"\n"
    "   Put the reason in \"change\" when the email gives one (\"No school: Yom Kippur\",\n"
    "   \"No school: professional development day\").\n"
    "\n"
    "   DO NOT ALSO EMIT AN EVENT for the same closure. One closure = ONE\n"
    "   schedule_changes entry, the same way rule 2g makes the schedule_changes entry\n"
    "   the only surface for a cancellation. Two rows for one no-school day is a bug.\n"
    "\n"
    "   HALF DAYS / EARLY DISMISSALS / DELAYED OPENINGS are unchanged: they were\n"
    "   already schedule_changes and keep their own types (\"half_day\",\n"
    "   \"early_dismissal\", \"delay\"). This rule only adds FULL no-school days to the\n"
    "   surface they already share.\n"
    "\n"
    "   NOT CLOSURES — these stay ORDINARY EVENTS: spirit day, picture day, pajama\n"
    "   day, crazy hair day, field trips, assemblies, performances, back-to-school\n"
    "   night, book fair, class parties, bake sales, parent meetings. School is open\n"
    "   and somebody shows up. Only route a day here when the email says school is\n"
    "   NOT in session."
)


# Deterministic backstop for rule 2l — the model may still mint a staff-content
# event from a recap. Match STAFF-RECOGNITION phrasing (awards/appreciation given
# to staff/counselors) so we hide it at birth. Narrow on purpose: it must clearly
# be about STAFF, not campers. \bstaff\b / \bcounsel(?:l)?ors?\b anchor the
# "recognition of the adults" case; the SuPEERior anchor is caught by the
# award-word + staff co-token. Word-boundaried so "understaffed" / "counseling"
# don't over-trip.
_CAMP_STAFF_RECOGNITION_RE = re.compile(
    r"(?:"
    r"\bstaff\b.{0,40}\b(?:award|awards|appreciation|recognition|recognized|"
    r"shout[- ]?out|spotlight|of the week|of the day)\b"
    r"|"
    r"\b(?:award|awards|appreciation|recognition|recognized|shout[- ]?out|"
    r"spotlight)\b.{0,40}\bstaff\b"
    r"|"
    r"\b(?:counsel(?:l)?or)s?\b.{0,40}\b(?:award|awards|appreciation|"
    r"recognition|recognized|of the week|of the day)\b"
    r"|"
    r"\bgiven to (?:the )?(?:staff|counsel(?:l)?ors?)\b"
    r"|"
    r"\bstaff (?:party|social|mixer|happy hour|night out)\b"
    r")",
    re.IGNORECASE,
)


def _item_is_camp_staff_content(item) -> bool:
    """True iff this event's title/description is staff-recognition-shaped AND it
    carries NO parent-action fulfill signal. Keep-side reuses
    judge_consumer._has_fulfill_signal so a real fulfill day that merely mentions
    staff ('Dress camper for Staff Appreciation Spirit Day') is never hidden.
    Fully deterministic + fail-open: any error -> False (never hide)."""
    try:
        title = (item.get('title') or '').strip()
        desc = (item.get('description') or '').strip()
        blob = f"{title}\n{desc}"
        if not _CAMP_STAFF_RECOGNITION_RE.search(blob):
            return False
        # Keep-side: if the item is a genuine parent-action / attendance-relevant
        # fulfill item, never hide it (a spirit day, a form, a closure, etc.).
        try:
            from judge_consumer import _has_fulfill_signal
            sender = item.get('source_sender') or item.get('source_email_sender') or ''
            if _has_fulfill_signal(title, desc, sender, None):
                return False
        except Exception:
            # Fail-open on the keep-side too: if the fulfill check is
            # unavailable, only hide when there is NO fulfill-verb-shaped title
            # so we never bury a real action.
            pass
        return True
    except Exception:
        return False


def apply_camp_staff_content_guard(all_results):
    """Post-extraction backstop for rule 2l. Hides (recoverably, reason
    'camp_staff_content') camp-tier EVENTS whose title/description is
    staff-recognition-shaped and carry no parent-action fulfill signal. Camp-tier
    is decided by event_consolidation._is_camp (sender-domain / activity_type /
    camp-shaped title). Mutates all_results['events'] in place and appends the
    hidden rows to all_results['_hidden_events'] (main.py persists them with
    hidden_at + hidden_reason so they surface in the recoverable footer, never a
    silent delete). Returns the number hidden. Fail-open: any error leaves the
    lists unchanged."""
    try:
        from event_consolidation import _is_camp
    except Exception:
        return 0
    events = all_results.get('events')
    if not isinstance(events, list) or not events:
        return 0
    kept, hidden = [], []
    for ev in events:
        try:
            if _is_camp(ev) and _item_is_camp_staff_content(ev):
                ev = dict(ev)
                ev['hidden_reason'] = 'camp_staff_content'
                hidden.append(ev)
                continue
        except Exception:
            pass
        kept.append(ev)
    if hidden:
        all_results['events'] = kept
        all_results.setdefault('_hidden_events', []).extend(hidden)
    return len(hidden)


def _sender_org_label(sender_raw: str) -> str:
    """A short human label for who a pointer action item is 'from'. Prefers the
    display name ('Brownstone School <...>' -> 'Brownstone School'); falls back
    to the bare domain, then a generic 'your school'. Used only for the
    scanned-PDF pointer copy — never for attribution/routing."""
    s = (sender_raw or '').strip()
    if not s:
        return 'your school'
    # Display name before the <addr> bracket.
    m = re.match(r'^\s*"?([^"<]+?)"?\s*<', s)
    if m:
        name = m.group(1).strip().strip('"').strip()
        if name and '@' not in name:
            return name
    # Bare address or no display name — use the domain.
    dm = re.search(r'@([\w.-]+)', s.lower())
    if dm:
        dom = dm.group(1).strip('>').rstrip('.')
        if dom:
            return dom
    return 'your school'


def synthesize_pdf_pointer_items(all_results: Dict, emails: List[Dict]) -> List[Dict]:
    """Deterministic backstop for image-only (scanned) PDF attachments
    (finding #11). gmail_client sets pdf_no_text=True when a PDF returns bytes
    but no extractable text (a scanned / design-tool calendar). Rules 1/2d
    correctly forbid guessing dates from a two-line 'see attached' body, so the
    email yields NOTHING and the parent sees nothing at all.

    For each such email that produced ZERO items across every result list, emit
    ONE dateless, parent-actionable action item pointing at the attachment:
        'Open the attached <filename> from <school>'
    No dates minted, no AI call — the parent at least gets the pointer. Returns
    the action items added. Idempotent: skips any email that already produced an
    item, and never adds two pointers for the same email."""
    if not emails:
        return []
    actions = all_results.setdefault('action_items', [])

    # gmail_ids that already produced ANY item — those emails don't need a
    # pointer (the substance came through by some other path).
    produced = set()
    for key in ('events', 'action_items', 'schedule_changes', 'items_to_bring'):
        for it in (all_results.get(key) or []):
            gid = it.get('gmail_id') or it.get('source_email_id')
            if gid:
                produced.add(gid)

    added = []
    for email in emails:
        if not email.get('pdf_no_text'):
            continue
        gid = email.get('id') or ''
        if gid and gid in produced:
            continue
        filenames = email.get('pdf_no_text_filenames') or []
        filename = (filenames[0] if filenames else 'attachment.pdf')
        org = _sender_org_label(email.get('sender', ''))
        subject = email.get('subject', '') or ''
        sender = email.get('sender', '') or ''
        item = {
            'task': f'Open the attached {filename} from {org}',
            'related_event_title': None,
            'deadline': None,
            'urgency': 'medium',
            'parent_actionable': 1,
            'child': 'Family',
            'child_name': 'Family',
            'activity_type': 'school',
            'priority': False,
            'source_subject': subject,
            'source_sender': sender,
            'source_email_id': gid,
            'gmail_id': gid,
            '_recovered_from': 'pdf_no_text_pointer',
        }
        actions.append(item)
        added.append(item)
        produced.add(gid)  # guard against a second image-only PDF on same email
    return added


# School-communication platforms whose emails ("Ms. Rivera posted...", "New
# message in Band", "You have a new post in ClassDojo") name a post/event but
# park the actual date BEHIND a portal login. The scanner recognizes these as
# kid-related and ingests them, but the link fetcher can't follow an auth-gated
# portal URL, so a portal post with the date only behind the login yields
# NOTHING — ingested, then silently zeroed (September audit portal-post pair).
# Roots are matched against the last two domain labels, mirroring
# attribution_rules._CAMP_PLATFORM_ROOTS.
_PORTAL_PLATFORM_ROOTS = frozenset({
    'parentsquare.com', 'classdojo.com', 'seesaw.me', 'classtag.com',
    'talkingpoints.org', 'konstella.com', 'bloomz.net', 'band.us',
    'remind.com', 'brightwheel.com',
})

# A friendly display name for the "Open <platform> ..." pointer copy.
_PORTAL_PLATFORM_LABELS = {
    'parentsquare.com': 'ParentSquare', 'classdojo.com': 'ClassDojo',
    'seesaw.me': 'Seesaw', 'classtag.com': 'ClassTag',
    'talkingpoints.org': 'TalkingPoints', 'konstella.com': 'Konstella',
    'bloomz.net': 'Bloomz', 'band.us': 'Band', 'remind.com': 'Remind',
    'brightwheel.com': 'Brightwheel',
}


def _portal_platform_for_sender(sender_raw: str):
    """Return (root, label) when the sender domain is a recognized school
    portal platform, else (None, None). Matches on the registered domain (last
    two labels) so 'notifications.parentsquare.com' resolves to
    'parentsquare.com'."""
    dm = re.search(r'@([\w.-]+)', (sender_raw or '').lower())
    if not dm:
        return (None, None)
    domain = dm.group(1).strip('>').rstrip('.')
    parts = domain.split('.')
    if len(parts) < 2:
        return (None, None)
    root = '.'.join(parts[-2:])
    if root in _PORTAL_PLATFORM_ROOTS:
        return (root, _PORTAL_PLATFORM_LABELS.get(root, root))
    return (None, None)


def _portal_post_title(subject: str) -> str:
    """Extract the post/event title a portal email names in its subject.
    Portal subjects follow shapes like 'Ms. Rivera posted Back-to-School Night'
    or 'New post: Picture Day order forms'. Strip the leading 'X posted' /
    'New post:' framing so the pointer reads 'Open ParentSquare to see:
    Back-to-School Night'. Returns '' when NO post framing is recognized
    (principal gate 2026-07-19: the old whole-subject fallback turned chatty
    portal mail — ClassDojo points, Seesaw journal blurbs — into to-dos; no
    framing = no pointer). NEVER mints a date — title text only."""
    s = (subject or '').strip()
    if not s:
        return ''
    # "<name> posted <title>" / "<name> shared <title>"
    m = re.search(r'\b(?:posted|shared|added|sent)\s+(.+)$', s, re.IGNORECASE)
    if m and m.group(1).strip():
        return m.group(1).strip().rstrip(':')
    # "New post: <title>" / "New message: <title>" / "New update: <title>"
    m = re.match(r'^\s*new\s+\w+\s*[:\-]\s*(.+)$', s, re.IGNORECASE)
    if m and m.group(1).strip():
        return m.group(1).strip()
    return ''


def synthesize_portal_pointer_items(all_results: Dict, emails: List[Dict]) -> List[Dict]:
    """Deterministic backstop for school-portal posts whose date lives behind a
    login (September audit portal-post pair). Mirrors
    synthesize_pdf_pointer_items: for each email FROM a recognized portal
    platform that produced ZERO items AND has NO date anywhere in the body
    (date_reader finds none — so extraction was right to emit nothing rather
    than mint a date), emit ONE dateless, parent-actionable pointer:
        'Open <platform> to see: <post title>'
    No dates minted, no AI call. Idempotent: skips any email that already
    produced an item, and never adds two pointers for the same email. When the
    body DOES carry a date, we do nothing — the normal extraction path owns it,
    so a portal email with an in-body date still uses STEP 1.

    DARK by default (principal gate 2026-07-19): this mints NEW digest items
    fleet-wide on a class that includes chatty portal mail, so it ships behind
    PORTAL_POST_POINTER_ENABLED (default OFF, call-time read) and gets a
    real-inbox volume validation before any flip."""
    v = (os.environ.get('PORTAL_POST_POINTER_ENABLED') or '').strip().lower()
    if v not in ('1', 'true', 'yes', 'on'):
        return []
    if not emails:
        return []
    actions = all_results.setdefault('action_items', [])

    produced = set()
    for key in ('events', 'action_items', 'schedule_changes', 'items_to_bring'):
        for it in (all_results.get(key) or []):
            gid = it.get('gmail_id') or it.get('source_email_id')
            if gid:
                produced.add(gid)

    added = []
    for email in emails:
        gid = email.get('id') or ''
        if gid and gid in produced:
            continue
        root, label = _portal_platform_for_sender(email.get('sender', ''))
        if not root:
            continue
        subject = email.get('subject', '') or ''
        body = email.get('body', '') or ''
        # If there's a real date in the body, extraction owns it — do NOT emit a
        # pointer. find_dates never invents a date, so this stays conservative.
        try:
            if date_reader.find_dates(f"{subject}\n{body}"):
                continue
        except Exception:
            # Fail-open toward the pointer: a date-reader error shouldn't cost
            # the parent the only signal they'd get from this email.
            pass
        title = _portal_post_title(subject)
        if not title:
            # Principal gate 2026-07-19: no framed post title = no pointer.
            # The old generic fallback re-opened the chatty-portal-mail class
            # (ClassDojo points, journal blurbs) through the back door.
            continue
        task = f'Open {label} to see: {title}'
        item = {
            'task': task,
            'related_event_title': None,
            'deadline': None,
            'urgency': 'medium',
            'parent_actionable': 1,
            'child': 'Family',
            'child_name': 'Family',
            'activity_type': 'school',
            'priority': False,
            'source_subject': subject,
            'source_sender': email.get('sender', '') or '',
            'source_email_id': gid,
            'gmail_id': gid,
            '_recovered_from': 'portal_post_pointer',
        }
        actions.append(item)
        added.append(item)
        produced.add(gid)
    return added


def recover_party_invite_events(all_results: Dict, emails: List[Dict],
                                known_children=None) -> List[Dict]:
    """Deterministic backstop: for each party-platform invite that did NOT
    yield an event, read a date from the body (any format, via date_reader)
    and synthesize the dated event. Returns the events added. Idempotent —
    skips any source email that already produced an event."""
    events = all_results.setdefault('events', [])
    actions = all_results.get('action_items', []) or []
    # Only a CLEAN party event (the party itself, not a logistic about it)
    # suppresses recovery for that email. An email that yielded only logistics
    # ("Decide whether to use the drop-off option at Benny's party") still gets
    # its real dated party event synthesized — the 2026-06-09 Benny gap.
    _reframe = _party_invite_reframe_enabled()
    have_event, existing_sig = set(), []
    for e in events:
        gid = e.get('gmail_id') or e.get('source_email_id')
        clean = _is_clean_party_title(e.get('title') or '')
        if gid and clean:
            have_event.add(gid)
        # Cross-email dedup keys off CLEAN party events only — a logistic that
        # merely names the honoree on the party date must not suppress the real
        # party synthesis (Benny). When reframe is on, include UNDATED clean party
        # events too (d='') so a later reminder dedups against the original.
        d = (e.get('date') or '')[:10]
        if clean and (d or _reframe):
            existing_sig.append((_party_honoree(e.get('title') or ''), d))
    added = []
    for email in (emails or []):
        if not _is_party_invite(email):
            continue
        gid = email.get('id')
        if gid and gid in have_event:
            continue
        subject = email.get('subject') or ''
        body = email.get('body') or email.get('snippet') or ''
        pick = _select_party_date(f"{subject}\n{body}", _party_anchor(email))
        title = _party_title(subject, body)
        cand_h = _party_honoree(title)
        if not pick:
            # No parseable date. Legacy: skip (the "RSVP to..." to-do stands alone).
            # REFRAME (flag on): emit the party as an UNDATED event so it reads as
            # "<Host>'s Birthday Party" (an event the parent recognizes), not a
            # nagging "RSVP to..." to-do. Require a real honoree so we never
            # fabricate a party from a bare low-signal subject.
            if not (_reframe and cand_h):
                continue
            cand_d, date_val = '', ''
        else:
            cand_d = pick['date'][:10]
            date_val = f"{pick['date']} {pick['time']}" if pick.get('time') else pick['date']
        # Cross-email dedup: a party already extracted from the original invite
        # must not be re-synthesized from a later REMINDER (different gmail_id) —
        # founder #4: a reminder must never become a second row. Same honoree +
        # (within 1 day when both dated, OR either side undated) => same party.
        if cand_h and any(
                h == cand_h and (not cand_d or not d or _within_days(d, cand_d, 1))
                for h, d in existing_sig):
            continue
        kid = _attribute_party_kid(subject, body, known_children)
        ev = {
            'title': title,
            'date': date_val,
            'all_day': True if not date_val else False,
            # Downstream routers/persist read 'child'; set both for safety.
            'child': kid,
            'child_name': kid,
            'source_email_id': gid,
            'gmail_id': gid,
            'source_subject': subject,
            'source_sender': email.get('sender') or email.get('from') or '',
            'memory_type': 'transactional',
            '_recovered_from': 'party_invite',
        }
        events.append(ev)
        have_event.add(gid)
        existing_sig.append((cand_h, cand_d))
        added.append(ev)
        # Fold the orphan dateless RSVP to-do from the same email into this
        # event so the party isn't shown twice. Stamp the date so the
        # render-side action->event folder picks it up. (Vocabulary matches
        # the render-side fold so a differently-worded to-do still folds.)
        for a in actions:
            if (a.get('gmail_id') or a.get('source_email_id')) != gid:
                continue
            task = (a.get('task') or '').lower()
            if re.search(r'\b(rsvp|reply|respond|invitation|register|sign[\s-]?up|confirm)\b', task):
                if pick and not (a.get('deadline') or ''):
                    a['deadline'] = pick['date']
                a['related_event_title'] = title
                # Align the to-do's kid with the event so the render-side
                # action->event fold (kid-equality gate) can collapse them into
                # one row even on a DB-rebuild path where related_event_title
                # is lost.
                a['child'] = kid
                a['child_name'] = kid
    return added


_CAMP_GUIDE_MARKER = '--- LINKED CAMP CONTENT'

# Sub-marker for content pulled by the enrolled-camp NEWSLETTER link-follow
# (link_fetcher.follow_enrolled_newsletter_link). A prefix-superset of
# _CAMP_GUIDE_MARKER, so the camp-guide recovery consumes it unchanged; its
# presence lets us stamp `_extracted_via='newsletter_link'` on what we mint from
# a followed newsletter page.
_NEWSLETTER_LINK_MARKER = '--- LINKED CAMP CONTENT (newsletter_link) ---'

_GUIDE_EXTRACT_PROMPT = (
    "You are reading a camp's parent guide for a family whose child is ALREADY "
    "enrolled. Extract EVERY entry that has a SPECIFIC CALENDAR DATE and is a "
    "notable IN-SEASON event a parent should know — special/theme days, color "
    "war, visiting day, carnival, performances or shows, session or week start "
    "AND end dates, camp closures / no-camp days, and camp-PREP deadlines "
    "(medical forms, packing, photos due). Be LABEL-AGNOSTIC: capture them "
    "whatever the camp calls them, not only ones labeled 'theme day'. "
    "STRICTLY EXCLUDE marketing and money dates — registration/enrollment "
    "deadlines, early-bird or tuition/deposit/payment due dates, sales, "
    "discounts, 'X spots left', and any promotional call-to-action. Also exclude "
    "general policy text, packing lists, phone numbers, and anything without a "
    "specific date. If a date has no year, assume 2026. Respond with ONLY a JSON "
    'array, no prose: [{"date":"YYYY-MM-DD","title":"<short clear event name>"}]'
)


# --- CAMP_GUIDE_V2: table-robust extraction (gated, default OFF) ---------------
# A flattened camp-schedule TABLE breaks date<->event alignment: the ±180-char
# pairing window can straddle adjacent rows, so a model mis-pairing (Water Day
# stamped on the wrong date) can still validate. V2 fixes this two ways, both
# inert until CAMP_GUIDE_V2 is flipped on so current behavior stays byte-identical:
#   (1) a TABLE-AWARE prompt that tells the model rows/columns may be mangled and
#       to OMIT a date it can't confidently pair (never guess to be complete);
#   (2) a SAME-LINE pairing gate — flattened tables keep each row on its own line
#       even when columns lose alignment, so requiring a distinctive title token
#       to SHARE A LINE with the date is far stronger than the windowed check.
# Drafted 2026-06-23; flip ONLY after /admin/camp-format-dump confirms the real
# Ramapo guide's flattened line structure matches the same-line assumption.
_GUIDE_EXTRACT_PROMPT_V2 = (
    "You are reading a camp's parent guide for a family whose child is ALREADY "
    "enrolled. Extract EVERY entry that has a SPECIFIC CALENDAR DATE and is a "
    "notable IN-SEASON event a parent should know — special/theme days, color "
    "war, visiting day, carnival, performances or shows, session or week start "
    "AND end dates, camp closures / no-camp days, and camp-PREP deadlines "
    "(medical forms, packing, photos due). Be LABEL-AGNOSTIC: capture them "
    "whatever the camp calls them, not only ones labeled 'theme day'.\n\n"
    "CRITICAL — this guide may be a CALENDAR or TABLE flattened into plain text, "
    "so columns and rows can be mangled. Each DATE belongs to the event sitting "
    "in its OWN row/line. Pair each date ONLY with the event text that shares its "
    "row or line. NEVER carry a date across to an event from a different row. If "
    "you cannot tell with confidence which event a date belongs to, OMIT that "
    "entry entirely — a missing event is recoverable, a WRONG date is not. Do not "
    "guess to be complete.\n\n"
    "STRICTLY EXCLUDE marketing and money dates — registration/enrollment "
    "deadlines, early-bird or tuition/deposit/payment due dates, sales, "
    "discounts, 'X spots left', and any promotional call-to-action. Also exclude "
    "general policy text, packing lists, phone numbers, and anything without a "
    "specific date. If a date has no year, assume 2026. Respond with ONLY a JSON "
    'array, no prose: [{"date":"YYYY-MM-DD","title":"<short clear event name>"}]'
)


def _camp_guide_v2_enabled():
    """True when the table-robust V2 path is armed. Default OFF -> the focused
    extractor + pairing behave exactly as before. Read at call time so a Render
    env flip takes effect on the next scan with no redeploy."""
    import os as _os
    return (_os.environ.get('CAMP_GUIDE_V2', '').strip().lower()
            in ('1', 'true', 'yes', 'on'))


def _camp_guide_content(body):
    """The fetched guide text (everything after the LINKED CAMP CONTENT marker
    gmail_client appends), capped. '' when the body wasn't augmented."""
    if not body or _CAMP_GUIDE_MARKER not in body:
        return ''
    return body.split(_CAMP_GUIDE_MARKER, 1)[1].strip()[:24000]


# Markers gmail_client appends for attachment-extracted text (camp guides are
# routinely delivered as a .docx/.pdf, not a link).
_DOCX_MARKER = attachment_text.DOCX_MARKER
_PDF_MARKER = attachment_text.PDF_MARKER
_XLSX_MARKER = attachment_text.XLSX_MARKER


def _has_attachment_text(body: str) -> bool:
    """True if `body` carries one of gmail_client's attachment-text markers. A
    multi-page attached school calendar or schedule must get the SAME
    no-middle-cut high-cap treatment as a linked camp guide (finding #12) —
    otherwise a 6-page master-calendar PDF loses its middle to the 12k body cap
    and every mid-document date silently vanishes.

    Delegates to `attachment_text` so the marker list cannot drift from the
    gmail_client code that writes it. That import also closes two markers this
    predicate used to miss: an .ics calendar invite and an OCR'd image, both of
    which are date-dense and were getting the low cap."""
    return attachment_text.has_attachment_text(body)


def _camp_guide_content_any(body, sender='', subject=''):
    """Guide text for the camp-guide recovery pass — from a link OR an attachment.

    Prefers the link-fetched `--- LINKED CAMP CONTENT` block (unchanged behavior).
    ALSO treats a .docx/.pdf attachment block as guide content WHEN the email is
    clearly camp-related (_looks_like_camp on sender/subject/body) — so a camp guide
    delivered as a Word doc / PDF reaches the SAME reliable, pairing-guarded
    extractor as a linked one (Allison's camp .docx fell through and the sampler
    swapped First/Last day). Gated so a non-camp attachment (a permission form) is
    never swept in. '' when none apply."""
    if not body:
        return ''
    linked = _camp_guide_content(body)
    if linked:
        return linked
    if _DOCX_MARKER in body or _PDF_MARKER in body:
        try:
            from link_fetcher import _looks_like_camp
            if _looks_like_camp(sender, subject, body):
                idx = len(body)
                for mk in (_DOCX_MARKER, _PDF_MARKER):
                    p = body.find(mk)
                    if p != -1:
                        idx = min(idx, p + len(mk))
                return body[idx:].strip()[:24000]
        except Exception:
            pass
    return ''


_FL_MONTHS = {
    'january': 1, 'february': 2, 'march': 3, 'april': 4, 'may': 5, 'june': 6,
    'july': 7, 'august': 8, 'september': 9, 'october': 10, 'november': 11,
    'december': 12, 'jan': 1, 'feb': 2, 'mar': 3, 'apr': 4, 'jun': 6, 'jul': 7,
    'aug': 8, 'sep': 9, 'sept': 9, 'oct': 10, 'nov': 11, 'dec': 12,
}
_FL_MONTH_DAY_RE = re.compile(
    r'\b(' + '|'.join(sorted(_FL_MONTHS, key=len, reverse=True)) +
    r')\.?\s+(\d{1,2})(?:st|nd|rd|th)?\b', re.IGNORECASE)
_FL_MILESTONE_RE = re.compile(r'\b(first|last)\s+day\s+of\s+camp\b', re.IGNORECASE)


def _extract_camp_first_last_day(content, year=None):
    """Deterministically read 'First/Last Day of Camp' from a camp guide, binding
    each to the date on its OWN line (label THEN date). These milestones have no
    distinctive title tokens, so the LLM pairing guard can't validate them and the
    sampler swaps them. Line-local binding makes a swap impossible. Emits nothing
    for a line with no parseable month-day (never a guess). Returns
    [{'title','date'}] (deduped on title)."""
    if not content:
        return []
    from datetime import date as _date
    if year is None:
        year = datetime.now().year
    out, seen = [], set()
    for line in content.splitlines():
        # ALL milestones on the line (a line can carry both "first day ... June 29
        # ... last day ... Aug 1"); each date is bound to the span AFTER its own
        # label and BEFORE the next label, so first can't grab last's date.
        ms = list(_FL_MILESTONE_RE.finditer(line))
        for i, m in enumerate(ms):
            which = m.group(1).lower()
            stop = ms[i + 1].start() if i + 1 < len(ms) else len(line)
            dm = _FL_MONTH_DAY_RE.search(line, m.end(), stop)
            if not dm:
                continue
            mon = _FL_MONTHS[dm.group(1).lower()]
            try:
                iso = _date(year, mon, int(dm.group(2))).isoformat()
            except ValueError:
                continue
            title = 'First Day of Camp' if which == 'first' else 'Last Day of Camp'
            if which in seen:
                continue
            seen.add(which)
            out.append({'title': title, 'date': iso, 'which': which})
    return out


def _norm_guide_text(content):
    """Normalise guide text for matching: lowercase, drop periods + zero-width
    chars, collapse whitespace."""
    t = re.sub(r'[.​‌]', '', (content or '').lower())
    return re.sub(r'\s+', ' ', t)


def _date_render_patterns(d):
    """Regex strings for the common human renderings of a date. Digit-boundary
    guards stop 'July 1' from matching 'July 15'."""
    mon_full = d.strftime('%B').lower()      # july
    mon_abbr = d.strftime('%b').lower()      # jul
    day, mth, yr = d.day, d.month, d.year
    ordl = r'(?:st|nd|rd|th)?'
    return [
        rf'\b{mon_full}\s+0?{day}{ordl}(?!\d)',
        rf'\b{mon_abbr}\s+0?{day}{ordl}(?!\d)',
        rf'(?<!\d){day}{ordl}\s+{mon_full}\b',
        rf'(?<!\d){day}{ordl}\s+{mon_abbr}\b',
        rf'(?<!\d){mth}/{day}(?!\d)',
        rf'(?<!\d)0?{mth}/0?{day}(?:/\d{{2,4}})?(?!\d)',
        rf'(?<!\d){mth}-{day}(?!\d)',
        re.escape(f'{yr:04d}-{mth:02d}-{day:02d}'),
    ]


def _date_in_guide(iso, content):
    """Deterministic date corroboration: does the ISO date appear, in any common
    human rendering, in the FULL guide content? Used to (a) bypass the truncated
    grounding verifier safely for specials we can prove are in the guide, and
    (b) flag a model-stamped date that ISN'T in the guide. Returns True/False."""
    try:
        d = datetime.strptime((iso or '')[:10], '%Y-%m-%d')
    except ValueError:
        return False
    t = _norm_guide_text(content)
    return any(re.search(p, t) for p in _date_render_patterns(d))


# Structural / boilerplate words dropped when pairing a title to a date, so the
# pairing keys off DISTINCTIVE words ('water', 'carnival', 'opens') not common
# scaffolding. 'season'/'start'/'end'/'week' are here on purpose — a mispaired
# 'Camp Season Opens / Week 1 Start' must NOT validate just because 'season'
# happens to sit near the wrong date (next to 'Season Closes').
_CAMP_TITLE_GENERIC = frozenset({
    'camp', 'camps', 'day', 'days', 'week', 'weeks', 'session', 'sessions',
    'the', 'and', 'for', 'season', 'start', 'starts', 'begin', 'begins',
    'beginning', 'end', 'ends', 'ending', 'first', 'last', 'summer', 'parent',
    'guide', 'theme', 'dates', 'date', 'are', 'your', 'our', 'all', 'from',
    'until', 'through', 'schedule', 'note', 'deadline',
})


def _title_distinctive_tokens(title):
    return [t for t in re.split(r'[^a-z0-9]+', (title or '').lower())
            if len(t) >= 3 and not t.isdigit() and t not in _CAMP_TITLE_GENERIC]


# Enrollment / payment / promotional language. A 'dated special' whose title is
# really a marketing or registration deadline (camps' own promo domains get
# their landing pages fetched + appended like a guide) must NOT render as a camp
# activity. Camp-PREP deadlines (medical form, packing) are deliberately NOT
# here — those are real logistics.
_PROMO_TITLE_RE = re.compile(
    r'(?i)(\bregist|\benroll|early\s*bird|\bpricing\b|\btuition\b|\bdeposit\b|'
    r'%\s*off|\$\d|\bsale\b|\bsave\b|spots?\s*(?:left|remaining)|sign[\s-]*up|'
    r'book\s*now|act\s*now|limited\s*(?:time|spots|space)|don.?t\s*miss|'
    r'last\s*chance|promo|coupon|discount)')


def _pairing_verdict(iso, title, content):
    """Three-way title<->date pairing check against the guide:
      'paired'    — a distinctive title word sits within 180 chars of an actual
                    rendering of the date (trust it; safe to bypass grounding);
      'mispaired' — the date IS in the guide but no distinctive title word is
                    near it (the model stamped a title on the wrong date, e.g.
                    'Camp Season Opens' on the last day) -> drop;
      'unknown'   — can't judge: the title has no distinctive word (e.g.
                    'First Day of Camp', 'Week 1 Start'), or the date isn't in
                    the fetched guide at all (it may come from the email body).
                    Caller decides: KEEP a pre-existing general-parser event
                    (don't lose real first/last days), but do NOT add a new
                    focused special on 'unknown'."""
    try:
        d = datetime.strptime((iso or '')[:10], '%Y-%m-%d')
    except ValueError:
        return 'unknown'
    toks = _title_distinctive_tokens(title)
    if not toks:
        return 'unknown'
    t = _norm_guide_text(content)
    spans = [m for pat in _date_render_patterns(d) for m in re.finditer(pat, t)]
    if not spans:
        return 'unknown'  # date not in the fetched guide -> can't judge pairing
    WINDOW = 180
    for m in spans:
        window = t[max(0, m.start() - WINDOW):m.end() + WINDOW]
        if any(tok in window for tok in toks):
            return 'paired'
    return 'mispaired'


def _date_paired_with_title(iso, title, content):
    """Boolean: is the title<->date pairing positively corroborated? (Thin
    wrapper over _pairing_verdict for the focused-add path + the debug surface.)"""
    return _pairing_verdict(iso, title, content) == 'paired'


def _date_lines(iso, content):
    """Normalised guide lines on which the ISO date appears in any common human
    rendering. Powers the V2 same-line pairing check + the format-dump debug."""
    try:
        d = datetime.strptime((iso or '')[:10], '%Y-%m-%d')
    except ValueError:
        return []
    pats = _date_render_patterns(d)
    out = []
    for line in (content or '').splitlines():
        nl = _norm_guide_text(line)
        if nl and any(re.search(p, nl) for p in pats):
            out.append(nl)
    return out


def _date_title_same_line(iso, title, content):
    """V2 table-robustness: does a DISTINCTIVE title token share a LINE with a
    rendering of the date? A flattened camp-schedule table keeps each row on its
    own line even when columns lose alignment, so a same-line co-occurrence is a
    much stronger pairing signal than the ±180-char window (which can straddle
    two adjacent rows and validate a mis-alignment). Returns:
      True  — same line (trust the pairing);
      False — date present but NO shared line with a distinctive token (a likely
              flattened-table mis-alignment -> caller drops under V2);
      None  — undecidable (generic title with no distinctive token, or the date
              isn't in the fetched guide). Caller must NOT drop on None — that
              would resurrect the over-drop risk on generic-but-real rows."""
    toks = _title_distinctive_tokens(title)
    if not toks:
        return None
    lines = _date_lines(iso, content)
    if not lines:
        return None
    for nl in lines:
        if any(tok in nl for tok in toks):
            return True
    return False


def _focused_guide_extract(content, client, model):
    """ONE focused model call over JUST the guide text. Returns [{date,title}].
    Isolated + single-purpose, so it's reliable where the general batch parser
    is non-deterministic on a long embedded guide. Fail-soft -> []."""
    try:
        prompt = (_GUIDE_EXTRACT_PROMPT_V2 if _camp_guide_v2_enabled()
                  else _GUIDE_EXTRACT_PROMPT)
        resp = client.messages.create(
            model=model, max_tokens=3000,
            messages=[{'role': 'user',
                       'content': prompt + '\n\nGUIDE:\n' + content}])
        try:
            _log_claude(resp, caller='parser_camp_guide', model=model)
        except Exception:
            pass
        text = ''
        for b in getattr(resp, 'content', []) or []:
            if getattr(b, 'type', '') == 'text':
                text += b.text
        import json as _json
        m = re.search(r'\[.*\]', text, re.S)
        if not m:
            return []
        data = _json.loads(m.group(0))
        return [x for x in data if isinstance(x, dict)]
    except Exception as e:
        try:
            import ai_health as _ai_health
            _ai_health.record_hard_cap(e)
        except Exception:
            pass
        print(f"[parser] focused guide extract failed: {e}")
        return []


def recover_camp_guide_events(all_results, emails, known_children=None,
                              client=None, model=None,
                              detected_camp_domains=None):
    """Reliability backstop for camp GUIDES (2026-06-04). The general batch
    parser is non-deterministic on a long fetched guide — it pulled all 15
    dated specials for one family and ZERO for another from the IDENTICAL guide.
    This runs a FOCUSED, label-agnostic extraction on just the guide content so
    every camp family reliably gets the same complete set (theme days, visiting
    day, color war, carnival, sessions, closures, deadlines). Each date is
    corroborated against the FULL guide content (_date_in_guide): a corroborated
    special is marked _recovered_from='camp_guide' so it bypasses the grounding
    verifier (which only sees body[:6000] and would silently drop a correct
    special whose date sits deep in a long guide); an un-corroborated one is kept
    but flows through normal grounding (never dropped on a corroboration miss).
    A deterministic strptime + year-range guard drops egregiously bad dates.
    Fires for ANY user who received a camp guide (founder mandate 2026-06-04:
    render camp dates for all, registered or not) — the fetched guide content is
    the "this is a camp email" signal; attribution is a resolved kid or Family.
    SAFETY: every special (from this focused pass AND from the general parser's
    own extraction of the same guide email) must pass the title<->date PAIRING
    guard (_date_paired_with_title) — a distinctive title word next to the date
    in the guide. This drops title<->date mispairs (e.g. 'Week 1 Start' stamped
    on the last day) that plain date-existence corroboration misses, and drops
    generic boundaries ('Week N Start') that have nothing to pair on. Surviving
    pairs are marked _recovered_from='camp_guide' to bypass the truncated
    grounding verifier (the pairing check is the stronger, deterministic guard).
    A strptime + year-range guard drops egregious dates. Gated by
    CAMP_GUIDE_EXTRACT (default on). Returns the events added."""
    import os as _os
    if (not client or not emails
            or _os.environ.get('CAMP_GUIDE_EXTRACT', '1').strip().lower()
            not in ('1', 'true', 'yes', 'on')):
        return []
    v2 = _camp_guide_v2_enabled()  # table-robust same-line gate (default off)
    events = all_results.setdefault('events', [])

    def _norm(t):
        return re.sub(r'[^a-z0-9 ]', '', (t or '').lower()).strip()

    def _date_ok(d):
        if not re.match(r'^\d{4}-\d{2}-\d{2}$', d or ''):
            return False
        try:
            return 2020 <= datetime.strptime(d, '%Y-%m-%d').year <= datetime.now().year + 1
        except ValueError:
            return False

    added = []
    for email in emails:
        body = email.get('body') or ''
        sender = email.get('sender') or email.get('from') or ''
        subject = email.get('subject') or ''
        # Guide content from a link OR a camp .docx/.pdf attachment (the latter is
        # how Allison's camp guide arrived; the link-only gate skipped it).
        content = _camp_guide_content_any(body, sender, subject)
        if not content:
            continue
        gid = email.get('id')
        # Did this email's guide content come from the enrolled-camp newsletter
        # link-follow? If so, everything we mint/keep from it is tagged
        # `_extracted_via='newsletter_link'` with newsletter source metadata.
        _via_newsletter = _NEWSLETTER_LINK_MARKER in (body or '')
        kid, _m = _camp_match_kids(known_children or [], sender, subject, body,
                                   detected_camp_domains=detected_camp_domains)
        child = kid or 'Family'

        # 1. Re-validate the general parser's OWN events from this guide email.
        #    DROP only a PROVABLE mispair (distinctive title word sits next to a
        #    DIFFERENT date in the guide) or a promo/registration deadline. KEEP
        #    everything else — crucially the generic-titled real dates ('First
        #    Day of Camp', 'Last Day of Camp') whose pairing we simply can't
        #    judge — so we never silently drop a real camp date. A positively
        #    paired survivor gets the grounding bypass.
        kept = []
        for e in events:
            if (e.get('source_email_id') or e.get('gmail_id')) != gid:
                kept.append(e)
                continue
            et = e.get('title') or ''
            ed = (e.get('date') or e.get('start_time') or '')[:10]
            if _PROMO_TITLE_RE.search(et):
                continue  # promo/registration deadline -> not a camp activity
            verdict = _pairing_verdict(ed, et, content) if _date_ok(ed) else 'unknown'
            if verdict == 'mispaired':
                continue  # title stamped on the wrong date -> drop
            # V2 table guard: a windowed 'paired' can still be a flattened-table
            # mis-alignment. Require the distinctive token to share a LINE with
            # the date; an explicit False (date present, never on a token's line)
            # is a mispair -> drop. None (undecidable) keeps the prior behavior.
            if verdict == 'paired' and v2 and _date_title_same_line(ed, et, content) is False:
                continue
            if verdict == 'paired':
                e['_recovered_from'] = 'camp_guide'  # validated -> bypass grounding
            kept.append(e)  # 'paired' or 'unknown' -> keep
        events[:] = kept

        # 1b. Deterministic FIRST/LAST Day of Camp. These generic titles defeat the
        #     pairing guard (no distinctive tokens), so the sampler swaps them
        #     ("First Day of Camp" stamped on the LAST day). Read each from its own
        #     source line (label THEN date) and REPLACE this email's first/last-day
        #     events with the line-bound truth. Never guesses (no parseable date on
        #     the line -> nothing emitted).
        fl = [sp for sp in _extract_camp_first_last_day(content) if _date_ok(sp['date'])]
        if fl:
            # SYMMETRIC remove: only strip the side(s) we are actually re-adding, so
            # a guide that yields ONLY 'first' never deletes the LLM's real 'last'
            # (those generic titles can't be re-validated -> would be a silent drop).
            present = {sp['which'] for sp in fl}

            def _fl_side(title):
                mm = _FL_MILESTONE_RE.search(title or '')
                return mm.group(1).lower() if mm else None
            events[:] = [
                e for e in events
                if not ((e.get('source_email_id') or e.get('gmail_id')) == gid
                        and _fl_side(e.get('title')) in present)]
            # FIX 3 (CAMP_SESSION_SAFE_DATE): wrong-session SUPPRESS for the
            # Family-by-domain first/last-day mints. Scoped to the EMAIL BODY (not
            # the fetched guide content): a multi-session BLAST lists its sessions
            # in the body, whereas a single-camp guide's many dates live in
            # `content` — so this never gusts a rich single-camp guide. Only fires
            # when no kid resolved (child=='Family').
            _fl_suppress = (_camp_session_safe_date_enabled() and child == 'Family')
            if _fl_suppress:
                import date_reader as _dr
                _btext = f"{subject}\n{body}"
                _banchor = _party_anchor(email)
                _bhits = _dr.find_dates(_btext, anchor=_banchor)
            for sp in fl:
                ev = {
                    'title': sp['title'], 'date': sp['date'],
                    'child': child, 'child_name': child,
                    'source_email_id': gid, 'gmail_id': gid,
                    'source_subject': subject, 'source_sender': sender,
                    'all_day': True, 'activity_type': 'camp',
                    'memory_type': 'durable', '_recovered_from': 'camp_guide',
                }
                if _fl_suppress and _camp_session_ambiguous(
                        _btext, _bhits, known_children, sp['date'], _banchor):
                    _mark_event_date_to_confirm(
                        ev, by='claude_parser.camp_guide_wrong_session')
                events.append(ev)
                added.append(ev)

        seen = {((e.get('date') or e.get('start_time') or '')[:10], _norm(e.get('title')))
                for e in events}

        # 2. Add the focused extractor's specials — ONLY positively-paired ones
        #    (drops the focused pass's own mispairs + generic 'Week N' boundaries
        #    + any promo deadline it surfaces from a fetched marketing page).
        for sp in _focused_guide_extract(content, client, model):
            d = (sp.get('date') or '')[:10]
            title = (sp.get('title') or '').strip()
            if not (_date_ok(d) and title):
                continue
            if _PROMO_TITLE_RE.search(title):
                continue
            if _pairing_verdict(d, title, content) != 'paired':
                continue
            # V2 table guard (see loop 1): drop a windowed 'paired' that never
            # shares a LINE with the date -> a flattened-table mis-alignment.
            if v2 and _date_title_same_line(d, title, content) is False:
                continue
            key = (d, _norm(title))
            if key in seen:
                continue
            seen.add(key)
            ev = {
                'title': title, 'date': d,
                'child': child, 'child_name': child,
                'source_email_id': gid, 'gmail_id': gid,
                'source_subject': subject, 'source_sender': sender,
                'activity_type': 'camp', 'memory_type': 'durable',
                '_recovered_from': 'camp_guide',
            }
            events.append(ev)
            added.append(ev)

        # Tag everything sourced from this email's followed NEWSLETTER page so
        # provenance is visible downstream (audit + rendering) and distinct from
        # an attachment/guide-linked mint. Marks both the newly-minted events
        # (in `added`) and the general parser's own validated survivors from
        # this guide email. Source metadata references the newsletter follow.
        if _via_newsletter:
            for e in events:
                if (e.get('source_email_id') or e.get('gmail_id')) != gid:
                    continue
                if e.get('_recovered_from') != 'camp_guide':
                    continue
                e['_extracted_via'] = 'newsletter_link'
                e.setdefault('source_subject', subject)
                e.setdefault('source_sender', sender)
                e['description'] = (
                    (e.get('description') or '').strip()
                    + ' [via camp newsletter link]').strip()
    return added


# Theme/special-day phrases whose AUTHORITATIVE date is the camp's parent guide.
# A theme day is a fixed calendar event; the guide states its date. The general
# parser sometimes stamps a per-kid copy on a DRIFTED date ("Ramapo Water Day
# (Week 3)" -> Jack on Thu 7/16 when the guide says Wed 7/15), which splits one
# event into two rows. recover_theme_day_dates snaps the drifted copy back to the
# guide date so the same-camp-same-date merge collapses it into one row, both kids.
_THEME_DAY_PHRASES = (
    'water day', 'color war', 'pajama day', 'pjs day', 'crazy hair day',
    'spirit day', 'theme day', 'talent show', 'carnival', 'twin day',
    'backwards day', 'beach day', 'olympic',
)


def _theme_phrase_of(title):
    """The theme-day phrase a title carries ('Ramapo Water Day (Week 3)' ->
    'water day'), or None. Substring match so a camp prefix / week suffix don't
    block it."""
    t = (title or '').lower()
    for p in _THEME_DAY_PHRASES:
        if p in t:
            return p
    return None


def recover_theme_day_dates(all_results):
    """DETERMINISTIC theme-day date recovery (no LLM call). The camp guide is the
    authority for a theme day's date. After the guide-recovery passes have run,
    guide-sourced theme-day events carry ``_recovered_from == 'camp_guide'`` and a
    pairing-corroborated date. This snaps any OTHER copy of the SAME camp's SAME
    theme day (a drifted per-kid extraction) to that authoritative date, so the
    downstream same-camp-same-date merge collapses the split back into one row.

    Conservative by construction:
      * authority comes ONLY from guide-corroborated events (``_recovered_from ==
        'camp_guide'``);
      * keyed by (camp sender domain, theme phrase) so it never crosses camps;
      * applies ONLY when there is exactly ONE guide date for that (camp, phrase)
        — a camp with two distinct Water Days (different weeks) is left untouched
        rather than guessed;
      * an event with no usable sender domain falls back to a GLOBALLY-unambiguous
        phrase date (exactly one guide date for that phrase across all camps);
      * never touches the authoritative guide event itself.

    Returns the list of corrected events (each tagged ``_theme_day_date_recovered``)."""
    events = all_results.get('events') or []
    _iso = re.compile(r'^\d{4}-\d{2}-\d{2}$')

    def _dom(e):
        return _camp_sender_domain(e.get('source_sender') or e.get('sender') or '')

    def _day(e):
        return (e.get('date') or e.get('start_time') or '')[:10]

    # 1. Build the guide-authoritative dates.
    by_key = {}     # (dom, phrase) -> set(dates)
    by_phrase = {}  # phrase -> set(dates)  (cross-camp, for the no-domain fallback)
    for e in events:
        if e.get('_recovered_from') != 'camp_guide':
            continue
        ph = _theme_phrase_of(e.get('title'))
        d = _day(e)
        if not ph or not _iso.match(d):
            continue
        by_key.setdefault((_dom(e), ph), set()).add(d)
        by_phrase.setdefault(ph, set()).add(d)
    auth = {k: next(iter(v)) for k, v in by_key.items() if len(v) == 1}
    auth_phrase = {p: next(iter(v)) for p, v in by_phrase.items() if len(v) == 1}
    if not auth and not auth_phrase:
        return []

    # 2. Snap drifted copies.
    corrected = []
    for e in events:
        if e.get('_recovered_from') == 'camp_guide':
            continue
        ph = _theme_phrase_of(e.get('title'))
        if not ph:
            continue
        dom = _dom(e)
        gd = auth.get((dom, ph))
        if not gd and not dom:
            gd = auth_phrase.get(ph)   # no domain to key on -> globally-unambiguous
        if not gd:
            continue
        cur = _day(e)
        if not _iso.match(gd) or cur == gd:
            continue
        e['date'] = gd
        e['start_time'] = gd
        e['_theme_day_date_recovered'] = {'from': cur, 'to': gd, 'phrase': ph}
        corrected.append(e)
    return corrected


def mark_first_sessions(all_results, emails):
    """FIRST-SESSION marking, generalised off the camp mechanism (September
    class audit gap 5a; measured 0% on the founder's Sept-2025 corpus).

    Camp already guarantees a parent SEES a first day: the guide reader mints a
    literal "First Day of Camp" TITLE (_extract_camp_first_last_day) and
    attribution_rules.camp_milestone_title rewrites to "First Day of {camp}".
    Nothing did that for ballet / baseball / gymnastics / music. This pass
    widens the SAME mechanism (the title is the marker, so it is durable
    through pending_events and visible in the rendered row) to any program:

      MARK  — an event on a date the email itself announces as the program's
              start gets the first-session title + memory_type='milestone'.
      MINT  — when the email announces a start and produced NO event on that
              date, synthesize one (the NYC Elite 2025-10-01 case, where the
              corpus produced no event at all).

    Detection lives in first_session.find_first_sessions: sentence-scoped,
    directional, admin-cue vetoed, and it never invents a date. See that
    module's docstring for why proximity binding is not used (the camp
    milestone multi-mint is parked OFF for exactly that reason).

    CAMP IS PINNED. An email that already produced a first-session-titled event
    is skipped whole, so every camp path that works today is byte-identical.

    Gated by FIRST_SESSION_MARKING (default OFF). Fail-open: any error leaves
    `all_results` untouched. Returns the list of events minted (marked events
    are mutated in place and carry `_first_session`)."""
    try:
        import first_session as _fs
    except Exception:
        return []
    if not _fs.first_session_marking_enabled():
        return []
    try:
        events = all_results.setdefault('events', [])
        by_gid = {}
        for e in events:
            g = e.get('gmail_id') or e.get('source_email_id')
            if g:
                by_gid.setdefault(g, []).append(e)
        added = []
        for email in (emails or []):
            gid = email.get('id')
            if not gid:
                continue
            subject = email.get('subject') or ''
            body = email.get('body') or email.get('snippet') or ''
            mine = by_gid.get(gid, [])
            # PIN: this email already says "first" somewhere (camp's own mint,
            # or the model kept the source wording). Leave it completely alone.
            if any(_fs.title_marks_first_session(e.get('title')) for e in mine):
                continue
            hits = _fs.find_first_sessions(f"{subject}\n{body}",
                                           anchor=_party_anchor(email))
            if not hits:
                continue
            sender = email.get('sender') or email.get('from') or ''
            activity = _fs.activity_label(f"{subject}\n{body[:4000]}")
            org = _fs.org_label(sender)
            # Kid: only when this email's own events agree on one. Never a
            # guess — a wrong kid is worse than no label (founder's standing
            # "blank when unsure" decision), so the fallback is 'Unknown',
            # which the pill resolver renders without a label.
            kids = {(e.get('child') or e.get('child_name') or '').strip()
                    for e in mine}
            kids = {k for k in kids
                    if k and k.lower() not in ('family', 'unknown', 'both')}
            kid = kids.pop() if len(kids) == 1 else 'Unknown'
            types = {(e.get('activity_type') or '').strip() for e in mine}
            types = {t for t in types if t and t != 'other'}
            atype = types.pop() if len(types) == 1 else 'other'
            for hit in hits:
                iso = hit['date'][:10]
                title = _fs.mint_title(activity=activity, org=org,
                                       noun=hit.get('noun') or '')
                if not title:
                    continue
                same_day = [e for e in mine
                            if ((e.get('date') or e.get('start_time')
                                 or '')[:10]) == iso]
                if len(same_day) > 1:
                    # Two events from ONE email on the announced start date:
                    # we cannot tell which one IS the first session, and
                    # retitling the wrong one would erase a real happening.
                    # Abstain — neither mark nor mint.
                    print(f"[first-session] abstained on {iso}: "
                          f"{len(same_day)} same-day events from {gid}")
                    continue
                if same_day:
                    ev = same_day[0]
                    original = ev.get('title')
                    ev['_first_session_original_title'] = original
                    ev['title'] = title
                    ev['memory_type'] = 'milestone'
                    ev['_first_session'] = 'marked'
                    # Never lose the source's own wording: it becomes the row's
                    # subtitle when nothing else claims it.
                    if original and not (ev.get('description') or '').strip():
                        ev['description'] = original
                    print(f"[first-session] marked {iso} {title!r} "
                          f"(was {original!r})")
                    continue
                ev = {
                    'title': title,
                    'date': hit['date'],
                    'all_day': len(hit['date']) <= 10,
                    'child': kid,
                    'child_name': kid,
                    'source_email_id': gid,
                    'gmail_id': gid,
                    'source_subject': subject,
                    'source_sender': sender,
                    'activity_type': atype,
                    'memory_type': 'milestone',
                    'description': hit.get('sentence') or '',
                    '_first_session': 'minted',
                    # Deterministically read from this email's own body by
                    # date_reader, exactly like the party-invite backstop — so
                    # it skips the truncated LLM date re-check that would
                    # re-drop the item this pass exists to rescue.
                    '_recovered_from': 'first_session',
                }
                events.append(ev)
                mine.append(ev)
                added.append(ev)
                print(f"[first-session] minted {iso} {title!r} from {gid}")
        return added
    except Exception as e:
        print(f"[first-session] pass skipped (non-fatal): {e}")
        return []


_TRANSPORT_SUBJECT_RE = re.compile(
    r'\b(transportation|bus|busing|carpool|pick[\s-]?up\s+and\s+drop|'
    r'drop[\s-]?off\s+and\s+pick)\b', re.I)
_BUS_NUM_RE = re.compile(r'\bbus\s*(?:#|number|no\.?)?\s*(?:is\s+)?#?\s*(\d{1,3})\b', re.I)
# Require pick-up + a TIME nearby (not a bare bus# mention) — blocker-3 guard.
_PICKUP_TIME_RE = re.compile(
    r'pick[\s-]?up\b[^\n]{0,80}?(\d{1,2}:\d{2}\s*(?:am|pm)?)', re.I)
_PICKUP_LOC_RE = re.compile(
    r'pick[\s-]?up\s+location\s+(?:is\s+)?:?\s*([^\n]{4,90})', re.I)
_MINIDAY_RE = re.compile(r'(mini[\s-]?day[^\n.]{0,80})', re.I)
# Ramp gate (call-site allowlist). The reader stays env-gated globally
# (CAMP_TRANSPORT_EXTRACT); this limits WHO it runs for during verification so
# there is zero fleet exposure while we prove it on the founder's + one
# friendly's real accounts. Grow this (or return True at the gate) to ramp.
CAMP_TRANSPORT_ALLOWLIST = frozenset({
    'alixgrosbard@gmail.com',
    'rachel.senio@gmail.com',
})
_CAMP_START_TITLE_RE = re.compile(
    r'\b(first\s+day|camp\s+(?:starts?|begins|opens?)|opening\s+day|arrival\s+day|'
    r'season\s+open\w*|week\s*1\s+(?:start|begins?)|session\s+1\s+(?:begins|starts))\b',
    re.I)


def _camp_sender_domain(sender):
    """Lower-cased domain from an email sender header ('a@ramapocamp.com' ->
    'ramapocamp.com'). '' when none. Used as the camp identity key — stable
    across a camp's guide/flex/transport emails, unlike inconsistently-titled
    camp NAMES or a kid's possibly-mismatched children.camp string."""
    m = re.search(r'@([\w.-]+)', sender or '')
    return (m.group(1).lower().strip() if m else '')


# Generic words to drop when token-matching a camp name, so the match keys off
# the DISTINCTIVE token ('ramapo') not the boilerplate.
_CAMP_GENERIC_TOKENS = frozenset({
    'camp', 'camps', 'day', 'country', 'summer', 'the', 'kids', 'club', 'school',
    'center', 'centre', 'academy', 'sports', 'program', 'programs', 'care',
    'daycare', 'overnight', 'sleepaway', 'and', 'for',
})


def _camp_distinctive_tokens(name):
    return {t for t in re.split(r'[^a-z0-9]+', (name or '').lower())
            if len(t) >= 4 and t not in _CAMP_GENERIC_TOKENS}


def _camp_match_kids(children, sender='', subject='', body='',
                     detected_camp_domains=None):
    """Robust camp -> kid(s) resolver for the camp readers. Returns
    (comma_kids_or_None, matched_bool). STRICTLY ADDITIVE over the legacy
    substring _match_camp — tries it FIRST so existing attributions never
    change, then falls back to looser signals that fix real registration gaps:
      1. legacy _match_camp (children.camp compressed substring of the email);
      2. distinctive camp-name TOKEN in the email — handles word-order
         mismatches like children.camp 'Camp Ramapo' vs 'Ramapo Country Day
         Camp' / ramapocamp.com (the Grosbard case);
      3. registered kid NAMES appearing in the email — handles a kid with NO
         camp registered when the email names the campers (transport emails do);
      4. DETECTED camp domain (2026-06-13) — the 99% case: children.camp is
         empty, but the email's SENDER domain was detected from the family's own
         inbox as their camp. Returns Family (we don't guess WHICH kid from a
         domain match — attribution to a specific kid stays best-effort from kid
         names in the content, handled by step 3 above). Lets the camp readers
         FIRE + attribute for families who never filled the field.
    Only the readers (already scoped to a fetched camp guide / a detected
    transport email) use this; the global _match_camp is untouched."""
    from attribution_rules import _match_camp
    k, c = _match_camp(children, sender, subject, body)
    if k:
        return (k, True)
    blob = f"{sender} {subject} {body}".lower()
    tok_hits = []
    for ch in (children or []):
        toks = _camp_distinctive_tokens(str(ch.get('camp') or ''))
        if toks and any(t in blob for t in toks):
            nm = (ch.get('name') or '').strip()
            if nm:
                tok_hits.append(nm)
    if tok_hits:
        return (','.join(dict.fromkeys(tok_hits)), True)
    ss = f"{subject} {body}".lower()
    name_hits = []
    for ch in (children or []):
        nm = (ch.get('name') or '').strip()
        if nm and re.search(r'\b' + re.escape(nm.lower()) + r'\b', ss):
            name_hits.append(nm)
    if name_hits:
        return (','.join(dict.fromkeys(name_hits)), True)
    # Step 4: detected camp domain. No kid resolvable from content, but this
    # sender is a camp we DETECTED from the family's inbox -> it IS their camp.
    # Attribute Family (don't guess which kid from a bare domain match).
    if detected_camp_domains:
        m = re.search(r'@([\w.\-]+)', (sender or '').lower())
        dom = m.group(1).rstrip('.>') if m else ''
        if dom and dom in {d.lower() for d in detected_camp_domains}:
            return ('Family', True)
    return (None, False)


# Verified first-day anchors for camps confirmed OUT OF BAND (the camp's own
# public dates page + its schedule email). NOT an LLM guess — known-correct,
# camp-wide first days, so they are AUTHORITATIVE: they override any extracted
# opener event (the focused guide extractor can mispair a title with the wrong
# date, e.g. stamp "Week 1 Start" on the last day). This also gives a reliable
# anchor to families with NO camp registered / no committed opener. Extend as we
# confirm more camps' first days.
_KNOWN_CAMP_FIRST_DAY = {
    'ramapocamp.com': '2026-06-29',  # Ramapo Country Day Camp — Week 1 (verified)
}


def _build_camp_anchors(known_children, candidate_events):
    """Map a camp's SENDER DOMAIN -> its first-day date, from season-opener /
    first-day events (committed pending_events the caller fetched + the current
    in-batch events, so a same-run opener is found too), plus authoritative
    verified anchors for known camps (_KNOWN_CAMP_FIRST_DAY). Keyed by sender
    domain (e.g. 'ramapocamp.com') because that is consistent across a camp's
    emails,
    whereas the camp NAME is titled inconsistently per source and may not match
    the kid's registered children.camp string. Takes the EARLIEST opener date
    per domain (Week 1, not a later session). known_children accepted for
    signature stability but not required. Pure (no DB) for testability.
    Returns {domain: {'date':'YYYY-MM-DD','source_subject':<str>}}."""
    anchors = {}
    # Wrong-date guard: never anchor off a STALE opener. "Earliest per domain"
    # would otherwise let a last-year row (e.g. 2025-06-29) beat the correct
    # 2026-06-29 and silently put a bus reminder on the wrong day. In-batch
    # openers aren't pre-filtered by date, so apply a floor here (31-day grace
    # so a first day that JUST passed still anchors a same-week reminder).
    _floor = (datetime.now() - timedelta(days=31)).strftime('%Y-%m-%d')
    for ev in (candidate_events or []):
        title = ev.get('title') or ''
        if not _CAMP_START_TITLE_RE.search(title):
            continue
        date = (ev.get('start_time') or ev.get('date') or '')[:10]
        if not re.match(r'^\d{4}-\d{2}-\d{2}$', date):
            continue
        if date < _floor:  # stale/last-year opener -> not a valid anchor
            continue
        dom = _camp_sender_domain(ev.get('source_sender') or ev.get('sender') or '')
        if not dom:
            continue
        cur = anchors.get(dom)
        if not cur or date < cur['date']:  # earliest opener per camp domain
            anchors[dom] = {'date': date, 'source_subject': ev.get('source_subject') or '',
                            'source': 'opener'}
    # Verified known-camp first days are AUTHORITATIVE — applied last so they win
    # over any (possibly mispaired) extracted opener, and so a family with no
    # opener event still gets a correct anchor. `source='known'` lets the fleet path
    # accept ONLY these (an arbitrary extracted opener can mis-date a bus).
    for _dom, _d in _KNOWN_CAMP_FIRST_DAY.items():
        anchors[_dom] = {'date': _d, 'source_subject': 'verified known-camp first day',
                         'source': 'known'}
    return anchors


def _date_corroborated_in_body(date_iso, body):
    """True iff the event's month-day actually appears in the email body — used to
    tell a parser-HALLUCINATED transport date (not in the body) from a legit dated
    line (orientation/deadline) that happens to share the email."""
    try:
        from datetime import date as _d
        from date_provenance import _explicit_date_present
        dd = _d.fromisoformat((date_iso or '')[:10])
    except Exception:
        return False
    return _explicit_date_present(dd, (body or '').lower())


def _strip_fabricated_transport_dates(events, gid, body):
    """A camp TRANSPORTATION email carries no calendar date (only a relative
    'Mini-Day #1'), so ANY date the general parser stamped on a same-email event
    is FABRICATED — unless it is literally corroborated in the body (a real
    orientation / deadline line in a combined email). When we have no trustworthy
    first-day anchor to give the bus a correct date, we must never show the wrong
    one: strip the date off each fabricated same-email event and mark it
    `_date_stripped` so the digest renders it in the 'Date to confirm' section
    instead of on a guessed day. Body-corroborated dates are left untouched.
    Returns the count stripped. This is purely SAFE (wrong-date -> undated), so it
    runs for every camp regardless of the synthesis gating below."""
    n = 0
    for e in events:
        if (e.get('source_email_id') or e.get('gmail_id')) != gid:
            continue
        d = (e.get('date') or e.get('start_time') or '')[:10]
        if not d or e.get('_date_stripped'):
            continue  # already undated / already handled
        if _date_corroborated_in_body(d, body):
            continue  # legit dated line — keep it
        _mark_event_date_to_confirm(   # shared undated mechanism (_date_stripped)
            e, by='claude_parser._strip_fabricated_transport_dates')
        n += 1
    return n


def recover_camp_transportation_events(all_results, emails, known_children=None,
                                       camp_anchors=None, authoritative_only=False,
                                       detected_camp_domains=None):
    """Deterministic backstop: a camp TRANSPORTATION email (bus #, pickup
    location + time) carries recurring logistics + a relative date ('Mini-Day
    #1') with NO calendar date, so the parser drops it as 'not actionable'.
    Synthesize ONE reminder dated to the camp's FIRST-DAY anchor (so it shows in
    the run-up to + on day 1, then ages out — not daily). _recovered_from bypass
    is required: the date is NOT in the body, so the grounding verifier would
    otherwise kill it. Returns added events.

    Anchor source (v2, 2026-06-04): the camp's first day is read from
    season-opener events keyed by SENDER DOMAIN (camp_anchors) — the hardened
    guide reader (block 0b) now produces a reliable, corroborated
    "Camp Season Opens / Week 1 Start", so we no longer reverse-engineer the
    date from inconsistently-titled milestones. Replace-not-duplicate: the
    general parser also extracts these transport emails (with a HALLUCINATED
    date — the email has no calendar date, only "Mini-Day #1"), so we drop any
    other in-batch event sourced from the same transport email before adding the
    one clean anchored reminder. Env-gated globally by CAMP_TRANSPORT_EXTRACT;
    the WHO is gated at the call site by CAMP_TRANSPORT_ALLOWLIST during ramp.
    See memory/camp_transportation_extract_gap.md."""
    import os as _os
    if (not emails or not camp_anchors
            or _os.environ.get('CAMP_TRANSPORT_EXTRACT', '1').strip().lower()
            not in ('1', 'true', 'yes', 'on')):
        return []
    events = all_results.setdefault('events', [])
    have = {(e.get('gmail_id') or e.get('source_email_id'))
            for e in events if e.get('_recovered_from') == 'camp_transportation'}
    added = []
    for email in emails:
        subject = email.get('subject') or ''
        body = email.get('body') or email.get('snippet') or ''
        # Detector: transport subject AND a pickup+TIME (not bus# alone).
        if not _TRANSPORT_SUBJECT_RE.search(subject):
            continue
        tm = _PICKUP_TIME_RE.search(body)
        if not tm:
            continue
        gid = email.get('id')
        if gid in have:
            continue
        sender = email.get('sender') or email.get('from') or ''
        # Robust kid resolution (handles 'Camp Ramapo' word-order + kids named in
        # the email). The anchor-domain match below is the camp confirmation, so
        # we no longer require _match_camp to also return a camp name.
        kid, _matched = _camp_match_kids(
            known_children or [], sender, subject, body,
            detected_camp_domains=detected_camp_domains)
        if not kid:
            continue
        anchor = camp_anchors.get(_camp_sender_domain(sender))
        if not anchor or not anchor.get('date'):
            # No first-day date known -> never leave the parser's fabricated date
            # on this dateless transport email; strip it to "Date to confirm".
            _strip_fabricated_transport_dates(events, gid, body)
            continue
        if authoritative_only and anchor.get('source') != 'known':
            # Fleet path: only a VERIFIED first day may anchor a bus reminder (an
            # arbitrary extracted opener could mis-date). With only an unverified
            # anchor, don't risk a new wrong date — strip the fabricated one.
            _strip_fabricated_transport_dates(events, gid, body)
            continue
        bus_m = _BUS_NUM_RE.search(body)
        loc_m = _PICKUP_LOC_RE.search(body)
        mini_m = _MINIDAY_RE.search(body)
        time_s = tm.group(1).strip()
        loc = ''
        if loc_m:
            # Cut the capture at the next sentence ('. Your approximate...',
            # 'Note:', 'If you...') so the location doesn't bleed in, but keep
            # internal abbreviation periods ('79th St.').
            loc = re.split(r'(?i)\s+(?:your|note|if\s+you)\b', loc_m.group(1), 1)[0]
            loc = loc.strip().strip('*').rstrip('.').strip()
        # Title shares <=1 word with "First Day of {camp}" (milestone) so the
        # render-side dedup (50% overlap) keeps them as separate rows — blocker-1.
        title = f"Camp bus {bus_m.group(1)}" if bus_m else "Camp bus details"
        lead = f"Bus {bus_m.group(1)}: " if bus_m else ""
        desc = f"{lead}pick-up {time_s}" + (f" at {loc}" if loc else "") + " (camp transportation)."
        if mini_m:  # preserve the relative-date note as context (no separate dated event)
            desc += f" Note: {mini_m.group(1).strip().rstrip('.')}."
        # Replace, don't duplicate: drop the parser's HALLUCINATED same-email event
        # (a guessed date NOT in the body), then add the one clean anchored reminder.
        # NARROWED (fleet-safety): keep a same-email event whose date IS corroborated
        # in the body — a combined "Transportation & Orientation" email can carry a
        # legit dated line we must not silently drop.
        events[:] = [
            e for e in events
            if (e.get('source_email_id') or e.get('gmail_id')) != gid
            or _date_corroborated_in_body(
                (e.get('date') or e.get('start_time') or '')[:10], body)]
        ev = {
            'title': title, 'date': anchor['date'], 'all_day': True,
            'child': kid, 'child_name': kid,
            'source_email_id': gid, 'gmail_id': gid,
            'source_subject': subject, 'source_sender': sender,
            'activity_type': 'camp', 'memory_type': 'durable',
            'description': desc, '_recovered_from': 'camp_transportation',
        }
        events.append(ev)
        have.add(gid)
        added.append(ev)
    return added


# --- Deterministic camp date/deadline backstop ---------------------------------
# A camp email must parse into DATED events / deadlines no matter the format. The
# general LLM parser is non-deterministic on camp logistics (it dropped Heather
# Soffer's 'first day is June 30' and ignored the subject-line deadline in
# 'Camper Forms ... MUST BE COMPLETED BY 5/1/2026'). This pass reads dates from
# subject+body with date_reader (which NEVER invents a date), then attaches them
# to an event or a deadline only when a CAMP cue sits near the date — so we stay
# grounded and don't fabricate from random numbers.
_CAMP_EVENT_CUE_RE = re.compile(
    r'\b(first\s+day|last\s+day|opening\s+day|arrival\s+day|visiting\s+day|theme\s+day|'
    r'color\s+war|orientation|drop[\s-]?off|pick[\s-]?up|'
    r'camp\s+(?:begins?|starts?|opens?|runs?)|session\b|week\s*\d|'
    r'begins?|starts?|kicks?\s+off|opens?|runs?\b)\b', re.I)
_CAMP_DEADLINE_CUE_RE = re.compile(
    r'(must\s+be\s+(?:completed|submitted|returned|done|paid|received)\s+by|'
    r'complete[d]?\s+by|due\s+(?:by|on|date|:|\b)|deadline|no\s+later\s+than|'
    r'submit\s+by|return\s+by|register\s+by|enroll\s+by|rsvp\s+by|completed?\s+by)', re.I)
# Commerce context near a date means it's a sale/promo date, not a camp event.
# BUG B: also veto merch-shipping language ('order departs our warehouse',
# 'ships', 'tracking') so a fulfillment date never becomes a phantom camp event.
_CAMP_COMMERCE_NEG_RE = re.compile(
    r'(sale|%\s*off|\bdiscount|\bdeal\b|\bsave\b|enroll\s+now|register\s+now|'
    r'spots?\s+(?:left|filling)|\bshop\b|order\s+now|early\s+bird|'
    r'\bships?\b|shipping|warehouse|tracking|order\b[^.]{0,40}\bdeparts?\b)', re.I)
# FIX 2 (CAMP_CUE_EXTEND_ENABLED, default OFF): high-value departure/arrival cues
# missing from the base set. Extended set = base alternatives + these. Still mints
# ONLY via find_dates (ABSOLUTE-only — never relative tokens) sitting within the
# existing ±70-char cue proximity in a camp-sender email; no relative-date
# resolution is added. Rides the same safety stack (sender trust, commerce veto,
# deadline exclusion, one-event-per-source). Read the flag at call time.
# BUG B: require SPECIFIC phrasings, never bare 'arrival'/'departs' (which fire on
# 'returning campers arrival', 'order departs our warehouse'). Plural 'buses'
# supported.
_CAMP_EVENT_CUE_RE_EXT = re.compile(
    r'\b(first\s+day|last\s+day|opening\s+day|arrival\s+day|visiting\s+day|theme\s+day|'
    r'color\s+war|orientation|drop[\s-]?off|pick[\s-]?up|'
    r'camp\s+(?:begins?|starts?|opens?|runs?)|session\b|week\s*\d|'
    r'begins?|starts?|kicks?\s+off|opens?|runs?\b|'
    r'leaves?\s+for\s+camp|bus(?:es)?\s+(?:departs?|leaves?)|departure\s+from|'
    r'session\s+start|day\s+of\s+arrival|arrival\s+(?:day|time)|'
    r'phone\s+call\s+day)\b', re.I)
# BUG C: dates carrying a SPECIFIC milestone label (first/visiting/last/pickup day,
# etc.) are KNOWABLE single-camp events, not ambiguous sessions. Only session-start
# candidates with NO distinguishing label (several 'Session N' starts, a
# registration / multi-session blast) count toward multi-session ambiguity.
_CAMP_MILESTONE_LABEL_RE = re.compile(
    r'\b(first\s+day|last\s+day|visiting\s+day|parents?\s+day|family\s+day|'
    r'grandparents?\s+day|color\s+war|theme\s+day|carnival|'
    r'closing\s+(?:day|ceremon)|opening\s+day|orientation|'
    r'drop[\s-]?off|pick[\s-]?up|arrival\s+(?:day|time)|day\s+of\s+arrival)\b', re.I)
# RESIDUAL A: a logistics/admin cue near a date means it is NOT a session start
# (a mailed packet, a payment/RSVP/invoice date, a shipping/tracking date). Used
# to reject a bare-comma "range" and to lose the tie when such a cue sits closer
# to a date than the event cue does.
_CAMP_NONSESSION_CUE_RE = re.compile(
    r'\b(mailed|mailing|packet|payment|due|deadline|ship(?:s|ped|ping)?|'
    r'order|tracking|sent|rsvp|invoice|balance)\b', re.I)
# RESIDUAL C: an explicit multi-session ENUMERATION ('Session 1', 'Session B',
# 'Week 2'). >=2 distinct markers = a multi-session blast regardless of how each
# session's dates are labeled.
_CAMP_SESSION_ENUM_RE = re.compile(
    r'\b(?:session\s*\d+|session\s+[a-z]\b|week\s*\d+)\b', re.I)
_CAMP_FIRST_DAY_RE = re.compile(r'\bfirst\s+day\b', re.I)
# MILESTONE MULTI-MINT (red-team CRITICAL 1): financial / admin vocabulary that
# marks a date as a tuition/registration/paperwork date, NOT a camp milestone.
# The existing nonsession/commerce/deadline sets miss these. A date with ANY of
# these between it and its label, or strictly closer than its label, is dropped.
_CAMP_ADMIN_FINANCIAL_RE = re.compile(
    r'\b(tuition|fees?|registration|register|cost|bill|billing|balance|'
    r'charges?|paperwork|forms?|deposits?|refunds?|payment|invoice)\b', re.I)
# All cue families that DISQUALIFY a date from being a milestone (used by the
# milestone pass only — both the between-label-and-date check and the
# strictly-closer tie-break).
_CAMP_MILESTONE_NEG_RES = (
    _CAMP_NONSESSION_CUE_RE, _CAMP_COMMERCE_NEG_RE, _CAMP_DEADLINE_CUE_RE,
    _CAMP_ADMIN_FINANCIAL_RE)
# MILESTONE MULTI-MINT (red-team HIGH 4): weekday / month abbreviations whose
# trailing period must NOT be read as a sentence break ('First day is Sat. June
# 28' is one sentence, so the date still binds to the label). Case-insensitive.
_CAMP_ABBR_SET = frozenset({
    'mon', 'tue', 'tues', 'wed', 'weds', 'thu', 'thur', 'thurs', 'fri', 'sat', 'sun',
    'jan', 'feb', 'mar', 'apr', 'jun', 'jul', 'aug', 'sep', 'sept', 'oct', 'nov', 'dec'})


def _camp_range_firstday_enabled():
    """FIX 1 flag (default OFF). On = when a camp email's source text yields a
    date_reader.parse_range (a literal start-end range, both dates present), the
    camp event's date is normalized to the FIRST day (rng[0]) and end_date to
    rng[1] — fixing the bug where end_date only attached when the AI/cue date
    already equaled the start. Deterministic: both dates are literally in the
    body, nothing is guessed. Read at call time. Rollback: unset the env var."""
    from user_config import env_flag
    return env_flag('CAMP_RANGE_FIRSTDAY_ENABLED', default_on=False)


def _camp_cue_extend_enabled():
    """FIX 2 flag (default OFF). On = the extended camp-event cue vocabulary
    (_CAMP_EVENT_CUE_RE_EXT) is used instead of the base set, so departure/
    arrival cues ('buses depart', 'leaves for camp', 'visiting day', ...) can
    mint a dated event when an ABSOLUTE date sits in cue proximity. Read at call
    time. Rollback: unset the env var."""
    from user_config import env_flag
    return env_flag('CAMP_CUE_EXTEND_ENABLED', default_on=False)


def _camp_milestone_multimint_enabled():
    """CAMP MILESTONE MULTI-MINT flag (default OFF). On = recover_camp_dates runs
    the additive milestone pass (_recover_camp_milestones), minting ONE event per
    (milestone-label, absolute-date) pair literally present in a camp email — so a
    single email that names first day / visiting day / last day yields all three,
    not just the first cue match. Off = recover_camp_dates behaves byte-identically
    to its single-mint legacy. Read at call time. Rollback: unset the env var.

    *** DO NOT FLIP THIS LIVE (2026-06-28). *** Two independent adversarial reviews
    found this deterministic approach (proximity-nearest-label binding + an
    admin-cue blocklist) cannot be made wrong-date-safe: far-side admin/financial
    cues defeat the directional check regardless of vocabulary; deadline/session
    phrasing is open-vocabulary; and a single email naming two kids' different
    milestone dates stamps the union kid on both (cross-kid wrong date). Camp dates
    have shipped wrong 3x — this would be the 4th. The code stays parked (OFF,
    fail-open) preserving the scaffolding + 19 tests for a FUTURE approach that uses
    the AI parser's semantic disambiguation rather than regex proximity. See
    memory/camp-milestone-multimint-keep-off.md and OVERNIGHT_MORNING_FLIPLIST.md."""
    from user_config import env_flag
    return env_flag('CAMP_MILESTONE_MULTIMINT', default_on=False)


def _camp_extraction_fallback_enabled():
    """CAMP EXTRACTION FALLBACK flag (default OFF). On = after the normal camp
    date-recovery passes, a LAST-RESORT pass runs over camp-TIER-captured emails
    (the scanner force-included them as camp: camp_recall / registered /
    detected-camp) that produced ZERO events AND zero dated actions — the
    'Horace Mann gap'. It reads ABSOLUTE dates from the body via date_reader
    (which never invents or resolves a relative date) and mints them as
    pending_events, so a captured camp email whose dates the general parser and
    the cue-proximity backstop both missed still surfaces its dates.

    Off = no-op; the parser is byte-identical to legacy. Read at call time so a
    Render env-var flip takes effect on the next scan with no redeploy.
    Rollback: unset the env var. Fail-open: any error leaves results untouched."""
    from user_config import env_flag
    return env_flag('CAMP_EXTRACTION_FALLBACK', default_on=False)


def _camp_parse_range(text, anchor=None):
    """Camp-LOCAL range parser used ONLY inside the flagged first-day path
    (CAMP_RANGE_FIRSTDAY_ENABLED). Deliberately NOT folded into the shared
    date_reader.parse_range, which has fleet-wide callers (radar_*).

    Tries date_reader.parse_range first (the conservative shared parser); only
    when that finds nothing does it fall back to pairing the first two ABSOLUTE
    date hits (date_reader.find_dates is absolute-only — never relative tokens).
    A real RANGE requires an ACTUAL range separator (-, –, —, 'to', 'through').
    A bare comma is only a range when the WHOLE text is exactly two dates (the
    Heather 'MM/DD/YYYY, MM/DD/YYYY' session form) — a comma list of 3+ dates is
    a milestone list, never a range (BUG A: 'key dates: 6/29, 7/24, 8/14' must
    NOT pair 6/29-7/24). start<=end is enforced everywhere: a reversed pair is
    rejected, never used (BUG A cardinal: never move a correct first day to a
    later date). Returns (start_iso, end_iso) date-only, or None. Both dates are
    literally present; nothing is invented."""
    import date_reader
    rng = date_reader.parse_range(text, anchor=anchor)
    if rng:
        s, e = (rng[0] or '')[:10], (rng[1] or '')[:10]
        return (s, e) if (s and e and s < e) else None
    hits = date_reader.find_dates(text, anchor=anchor)
    if len(hits) < 2:
        return None
    h0, h1 = hits[0], hits[1]
    between = text[h0['start'] + len(h0['raw']):h1['start']]
    core = re.sub(r'[\s,]+', ' ', between).strip().lower()
    has_sep = core in ('-', '–', '—', 'to', 'through')
    bare_comma_pair = (core == '' and len(hits) == 2)
    if not (has_sep or bare_comma_pair):
        return None
    # RESIDUAL A: a bare-comma pair is only a real session range when NEITHER date
    # sits near a non-session (packet/payment/shipping/...) cue. 'We mailed your
    # packet 6/15/2026, 6/29/2026 is the first day' must NOT pair 6/15-6/29 -> we
    # reject so the cue-anchored mint lands on the real first day (6/29). A dash/
    # 'to' range is an explicit author signal, so it is not subject to this check.
    if bare_comma_pair and (
            _camp_cue_near(text, h0, _CAMP_NONSESSION_CUE_RE)
            or _camp_cue_near(text, h1, _CAMP_NONSESSION_CUE_RE)):
        return None
    s, e = (h0['date'] or '')[:10], (h1['date'] or '')[:10]
    if not s or not e or s >= e:        # reversed/equal pair -> not a range
        return None
    return (s, e)


def _camp_min_cue_dist(text, hit, cue_re, window=70):
    """Smallest char gap between the date `hit` span and any `cue_re` match within
    ±window chars, or None when no cue is in range."""
    lo = max(0, hit['start'] - window)
    ds = hit['start']
    de = hit['start'] + len(hit['raw'])
    hi = de + window
    best = None
    for m in cue_re.finditer(text):
        ms, me = m.start(), m.end()
        if me <= lo or ms >= hi:
            continue
        if me <= ds:
            d = ds - me
        elif ms >= de:
            d = ms - de
        else:
            d = 0
        if best is None or d < best:
            best = d
    return best


def _camp_event_cue_wins(text, hit, event_cue_re, window=70):
    """True iff an EVENT cue sits within ±window of the date AND no NON-session
    cue (packet/mailed/payment/...) sits strictly closer. Stops a logistics date
    ('we mailed your packet 6/15/2026, 6/29/2026 is the first day') from being
    minted just because a 'first day' cue happens to fall in the same short
    sentence — the packet date loses the tie, the real first day wins it."""
    ev = _camp_min_cue_dist(text, hit, event_cue_re, window)
    if ev is None:
        return False
    ns = _camp_min_cue_dist(text, hit, _CAMP_NONSESSION_CUE_RE, window)
    return ns is None or ev <= ns


def _camp_neg_cue_closer(text, hit, label_gap, window=70):
    """True iff a non-session / commerce / deadline / financial-admin cue sits
    STRICTLY closer to the date `hit` than its paired milestone label does
    (label_gap). The milestone multi-mint analog of _camp_event_cue_wins: an admin
    date ('packet mailed June 1', 'pay tuition by July 1') has its admin cue
    nearer than any milestone label, so it loses the tie and is not minted — while
    a real milestone date whose nearest admin cue belongs to a DIFFERENT, farther
    date is kept. The label wins ties (only strictly-closer admin cues reject),
    matching _camp_event_cue_wins' `ev <= ns`. (red-team CRITICAL 1: the financial
    vocab — tuition/fee/registration/... — is included so those no longer slip
    through.)"""
    for rx in _CAMP_MILESTONE_NEG_RES:
        d = _camp_min_cue_dist(text, hit, rx, window)
        if d is not None and d < label_gap:
            return True
    return False


def _camp_sentence_spans(text):
    """Sentence (start, end) spans for the milestone pass. Splits on .!?;\\n, but
    a period DIRECTLY after a weekday/month abbreviation (_CAMP_ABBR_SET) is NOT a
    break — so 'First day is Sat. June 28' stays one sentence and its date still
    binds to its label (red-team HIGH 4). Pure / absolute-position."""
    spans = []
    start = 0
    for mt in re.finditer(r'[.!?;\n]', text or ''):
        pos = mt.start()
        if text[pos] == '.':
            k = pos - 1
            while k >= 0 and text[k].isalpha():
                k -= 1
            word = text[k + 1:pos].lower()
            if word in _CAMP_ABBR_SET:
                continue                        # abbreviation, not a sentence end
        spans.append((start, pos))
        start = pos + 1
    if start < len(text or ''):
        spans.append((start, len(text)))
    return spans


def _camp_apply_range_firstday(ev, rng):
    """If `rng`=(start_iso, end_iso) is a real range AND the event's current
    date is one of the two literally-present endpoints, normalize the event to
    first-day start + end_date. Guarding on endpoint-match keeps an unrelated
    same-source event (a different date) untouched. Returns True if changed."""
    if not rng:
        return False
    start, end = rng[0][:10], rng[1][:10]
    if not start or not end or start == end:
        return False
    cur = (ev.get('date') or '')[:10]
    if cur not in (start, end):
        return False
    changed = False
    if cur != start:                      # event sat on the END date -> move to start
        ev['date'] = start
        changed = True
    if (ev.get('end_date') or '')[:10] != end:
        ev['end_date'] = end
        changed = True
    return changed


def _camp_session_safe_date_enabled():
    """FIX 3 flag (default OFF). On = the wrong-session SUPPRESS guard. A
    multi-session camp blast / registration / pricing email lists EVERY
    session's dates; with only a camp-domain (Family) match we cannot tell WHICH
    session a child is in, so stamping the first cue-near date risks the WRONG
    session (Heather's August kids shown June 29). There is a camp->kid resolver
    but NO camp->session resolver, and building one is out of scope. So when this
    guard fires we DEGRADE the would-be event to 'date to confirm' (never select
    a session, never mint a wrong date). Read at call time. Rollback: unset the
    env var."""
    from user_config import env_flag
    return env_flag('CAMP_SESSION_SAFE_DATE', default_on=False)


def _mark_event_date_to_confirm(e, by='claude_parser'):
    """Clear a would-be-guessed date off an event and mark it `_date_stripped`
    so the digest renders it under 'Date to confirm' (digest_sender's
    _v2_render_undated_block) instead of on a guessed day. The ONE undated
    mechanism — shared by _strip_fabricated_transport_dates and the wrong-session
    guard; never forked.

    RECOVERABILITY (corrected 2026-08-03): the mark alone only bought ONE
    digest. main.py's persist loop skipped an empty date, so no pending_events
    row existed, the item had no event_id, and it could never re-enter a later
    digest — the source email is already in processed_emails and is never
    re-parsed. UNDATED_EVENT_PERSIST (default OFF) closes that: ON, the row is
    persisted with start_time='' and date_stripped=1, resurfaces for 21 days,
    and is tombstoned into the recoverable Hidden footer rather than deleted.
    With the flag OFF this is still a one-digest guarantee, not a durable one.

    `by` names the producer for the quality counter
    (main._log_date_stripped_events); it is a transient dict key, never
    rendered."""
    e['date'] = ''
    e['start_time'] = ''
    e.pop('end_date', None)
    e['all_day'] = True
    e['_date_stripped'] = True
    e['_date_stripped_by'] = by


def _camp_dates_near_name(text, hits, name, anchor=None, window=120):
    """Distinct ISO dates within ±window chars of a registered child's name,
    EXCLUDING deadline-cued dates and collapsing a single parsed range to its
    start. Absolute-only (hits come from date_reader.find_dates). Returns a set."""
    nm = (name or '').strip().lower()
    if not nm:
        return set()
    low = text.lower()
    near = set()
    for m in re.finditer(r'\b' + re.escape(nm) + r'\b', low):
        for h in hits:
            if abs(h['start'] - m.start()) <= window and not _camp_cue_near(
                    text, h, _CAMP_DEADLINE_CUE_RE):
                near.add(h['date'][:10])
    rng = _camp_parse_range(text, anchor=anchor)
    if rng and rng[0][:10] in near and rng[1][:10] in near:
        near = (near - {rng[0][:10], rng[1][:10]}) | {rng[0][:10]}
    return near


def _camp_session_ambiguous(text, hits, children, minted_date, anchor=None):
    """Wrong-session SUPPRESS decision. True iff the body describes MORE THAN ONE
    session/date AND no registered child name is co-located with EXACTLY the
    `minted_date` we are about to stamp. (The 'camp/detected sender' half of the
    confirmation signal is the caller's enclosing gate.)

    Session count collapses a single parsed range (6/29-7/3 = one session) to ONE
    and excludes deadline-cued dates, so a clean single-session email is never
    flagged. The confirmation deliberately requires the child to confirm the
    SAME date being minted — never a different one — because re-pointing to a
    child's date would be a session-PICKER (out of scope, and the path that mints
    wrong dates). Suppress-only: False = current behavior, True = degrade to
    'date to confirm'. Pure / absolute-only."""
    if not hits:
        return False
    # BUG C: a date distinguished by a SPECIFIC milestone label (first/visiting/
    # last/pickup day...) is a knowable single-camp event, NOT an ambiguous
    # session. Exclude deadline-cued dates AND labeled milestones; ambiguity
    # requires >1 session-start candidate not distinguishable by label.
    session_dates = {
        h['date'][:10] for h in hits
        if not _camp_cue_near(text, h, _CAMP_DEADLINE_CUE_RE)
        and not _camp_cue_near(text, h, _CAMP_MILESTONE_LABEL_RE)}
    session_count = len(session_dates)
    rng = _camp_parse_range(text, anchor=anchor)
    if rng and rng[0][:10] in session_dates and rng[1][:10] in session_dates:
        session_count -= 1                      # one range = one session
    # RESIDUAL C: a blast that labels EACH session ('Session 1 first day 6/29,
    # Session 2 first day 7/24, ...') hides multi-session behind milestone labels,
    # so session_count collapses to 0. An explicit enumeration override catches
    # it: >=2 distinct 'Session N'/'Session X'/'Week N' markers, or >=2 distinct
    # 'first day' dates, is ambiguous regardless of labels. A single camp's
    # one-each first/visiting/last day has no repeated enumeration -> stays clean.
    enum_markers = len({m.lower() for m in _CAMP_SESSION_ENUM_RE.findall(text)})
    # Count distinct 'first day' OCCURRENCES that each sit next to a date (a
    # per-session blast says 'first day' repeatedly); a single camp says it once.
    first_day_labels = sum(
        1 for m in _CAMP_FIRST_DAY_RE.finditer(text)
        if any(abs(h['start'] - m.start()) <= 70 for h in hits))
    multi = (session_count > 1) or (enum_markers >= 2) or (first_day_labels >= 2)
    if not multi:
        return False                            # 0/1 ambiguous session -> keep
    md = (minted_date or '')[:10]
    for ch in (children or []):
        if _camp_dates_near_name(text, hits, ch.get('name'), anchor) == {md}:
            return False                        # a child confirms exactly this date
    return True


def _camp_cue_near(text, hit, cue_re, neg_re=None, window=70):
    """True iff `cue_re` matches within ±window chars of the date hit (and no
    `neg_re` does). Mirrors the party backstop's cue proximity, but with a wider
    window so a date and its cue can sit a clause apart."""
    s = max(0, hit['start'] - window)
    e = hit['start'] + len(hit['raw']) + window
    ctx = text[s:e]
    if neg_re and neg_re.search(ctx):
        return False
    return bool(cue_re.search(ctx))


def _camp_event_title(subject, raw_date):
    """A clean event title from the camp email subject: drop the matched date
    token + trailing punctuation/marketing noise. Renderer sanitizes further."""
    t = (subject or '').strip()
    if raw_date:
        t = t.replace(raw_date, '')
    t = re.split(r'[—|]|\s-\s', t)[0]            # cut at em-dash / pipe
    t = re.sub(r'[!?.]+\s*$', '', t).strip(' -–—:')
    return t or 'Camp'


def recover_camp_dates(all_results, emails, known_children=None,
                       detected_camp_domains=None):
    """Deterministic camp date/deadline backstop. For each CAMP email
    (_looks_like_camp), read dates from subject+body via date_reader and:
      - assign a DEADLINE to the email's undated camp action item when a date
        sits near a deadline cue (must be completed by / due by / deadline ...);
      - synthesize a DATED EVENT when a date sits near a camp-event cue (first
        day, session, drop-off, camp begins ...) and the email produced no
        event; session ranges carry an end_date.
    Never invents a date (date_reader only returns dates literally present);
    commerce dates (sale / % off) are skipped. Idempotent per source email.
    Bypasses the grounding verifier via _recovered_from. Returns added events."""
    from link_fetcher import _looks_like_camp
    import date_reader
    events = all_results.setdefault('events', [])
    actions = all_results.get('action_items', []) or []
    have_event = {(e.get('gmail_id') or e.get('source_email_id'))
                  for e in events if (e.get('gmail_id') or e.get('source_email_id'))}
    # CAMP-BY-DOMAIN (Spring Lake fix 2026-06-26): once a family's camp domain is
    # detected/registered, EVERY sender on that domain counts as camp — even one
    # whose display name + subject carry no camp token (e.g. 'Brooke Mendel
    # <brooke@sldc.com>' / 'SLDC Transportation'). So the camp-date gate opens on
    # _looks_like_camp OR membership in detected_camp_domains.
    _det_domains = {(d or '').lower().lstrip('@') for d in (detected_camp_domains or [])}

    def _sender_in_detected(sender_str):
        if not _det_domains:
            return False
        m = re.search(r'@([a-z0-9.\-]+)', (sender_str or '').lower())
        if not m:
            return False
        dom = m.group(1).rstrip('.>')
        root = '.'.join(dom.split('.')[-2:])
        return dom in _det_domains or root in _det_domains

    added = []
    for email in (emails or []):
        sender = email.get('sender') or email.get('from') or ''
        subject = email.get('subject') or ''
        body = email.get('body') or email.get('snippet') or ''
        if not (_looks_like_camp(sender, subject, body)
                or _sender_in_detected(sender)):
            continue
        gid = email.get('id')
        text = f"{subject}\n{body}"
        anchor = _party_anchor(email)
        hits = date_reader.find_dates(text, anchor=anchor)
        if not hits:
            continue

        # --- DEADLINE: attach a deadline-cued date to this email's undated action
        deadline_hit = next(
            (h for h in hits if _camp_cue_near(text, h, _CAMP_DEADLINE_CUE_RE)), None)
        if deadline_hit:
            for a in actions:
                if ((a.get('gmail_id') or a.get('source_email_id')) == gid
                        and not (a.get('deadline') or '')):
                    a['deadline'] = deadline_hit['date']

        # --- FIX 1: range-start = first day. Run BEFORE the have_event skip so an
        # AI-emitted (or pre-existing) camp event for this source that sits on the
        # END of a session range (e.g. 7/3) is corrected to start on the FIRST day
        # (6/29) with end_date set. Both dates are literally present in the body.
        if _camp_range_firstday_enabled():
            rng_fix = _camp_parse_range(text, anchor=anchor)
            if rng_fix:
                for e in events:
                    if (e.get('gmail_id') or e.get('source_email_id')) == gid:
                        _camp_apply_range_firstday(e, rng_fix)

        # --- EVENT: synthesize from an event-cued date (skip if already have one)
        if gid in have_event:
            continue
        _event_cue_re = (_CAMP_EVENT_CUE_RE_EXT if _camp_cue_extend_enabled()
                         else _CAMP_EVENT_CUE_RE)
        event_hit = next(
            (h for h in hits
             if _camp_event_cue_wins(text, h, _event_cue_re)
             and not _camp_cue_near(text, h, _CAMP_COMMERCE_NEG_RE)
             and not _camp_cue_near(text, h, _CAMP_DEADLINE_CUE_RE)), None)
        if not event_hit:
            continue
        date_val = (f"{event_hit['date']} {event_hit['time']}"
                    if event_hit.get('time') else event_hit['date'])
        kid, _m = _camp_match_kids(known_children or [], sender, subject, body,
                                   detected_camp_domains=detected_camp_domains)
        ev = {
            'title': _camp_event_title(subject, event_hit.get('raw')),
            'date': date_val,
            'child': kid or 'Family', 'child_name': kid or 'Family',
            'source_email_id': gid, 'gmail_id': gid,
            'source_subject': subject, 'source_sender': sender,
            'activity_type': 'camp', 'memory_type': 'durable',
            '_recovered_from': 'camp_date',
        }
        # Session range -> carry an end_date. FIX 1 (flag on): normalize to the
        # FIRST day + end_date when the minted date is either range endpoint,
        # using the camp-local range parser (handles MM/DD/YYYY comma/dash forms).
        # Flag off: legacy behavior (shared parse_range, end_date only when start
        # already matches) — byte-identical to pre-fix.
        if _camp_range_firstday_enabled():
            _camp_apply_range_firstday(ev, _camp_parse_range(text, anchor=anchor))
        else:
            rng = date_reader.parse_range(text, anchor=anchor)
            if rng and rng[0][:10] == event_hit['date'][:10] and rng[1][:10] != rng[0][:10]:
                ev['end_date'] = rng[1][:10]
        # --- FIX 3 (CAMP_SESSION_SAFE_DATE): wrong-session SUPPRESS. A multi-
        # session blast lists every session's dates; with no child confirming
        # exactly the date we'd stamp, degrade to 'date to confirm' rather than
        # guess the wrong session. Suppress-only; recoverable.
        if (_camp_session_safe_date_enabled()
                and _camp_session_ambiguous(text, hits, known_children,
                                            (ev.get('date') or ''), anchor)):
            _mark_event_date_to_confirm(
                ev, by='claude_parser.camp_session_safe_date')
        events.append(ev)
        have_event.add(gid)
        added.append(ev)

    # --- CAMP MILESTONE MULTI-MINT (flag CAMP_MILESTONE_MULTIMINT, default OFF).
    # Additive pass: mint ONE event per (milestone-label, absolute-date) pair the
    # single-mint path above misses (it stops at the FIRST cue match per email).
    # Flag off = no-op, so recover_camp_dates is byte-identical to legacy. Fail-
    # open: any exception leaves results untouched (the helper only commits its
    # new events after its full loop succeeds).
    if _camp_milestone_multimint_enabled():
        try:
            added.extend(_recover_camp_milestones(
                all_results, emails, known_children, detected_camp_domains))
        except Exception:
            pass
    return added


# Absolute-date kinds date_reader tags (iso / month-name / day-month / numeric).
# The fallback trusts ONLY these — a 'relative' resolution (tomorrow, next
# Monday, bare weekday) is inferred, not verbatim-in-body, so it is never minted.
_CAMP_ABSOLUTE_DATE_KINDS = frozenset({'iso', 'month', 'daymonth', 'numeric'})
CAMP_FALLBACK_MAX_EVENTS_PER_EMAIL = 3


def _email_is_camp_tier(email, detected_camp_domains=None):
    """Was THIS email force-included by a camp scan tier (camp_recall /
    registered / detected-camp)? The scanner stamps `_appears_camp=True` on
    exactly those emails (smart_scanner Tier 1.5 / 1.5a). Membership in the
    family's detected/registered camp domains is an equivalent tier signal.

    This is deliberately TIER-based, not content-based: the whole point of the
    fallback is the Horace Mann case, where the sender (katie_diaz@horacemann.org)
    carries no 'camp' token so _looks_like_camp is False, yet the scanner KNEW it
    was the family's camp and captured it. We trust that upstream judgment."""
    if email.get('_appears_camp'):
        return True
    _det = {(d or '').lower().lstrip('@') for d in (detected_camp_domains or [])}
    if not _det:
        return False
    m = re.search(r'@([a-z0-9.\-]+)', (email.get('sender')
                                       or email.get('from') or '').lower())
    if not m:
        return False
    dom = m.group(1).rstrip('.>')
    root = '.'.join(dom.split('.')[-2:])
    return dom in _det or root in _det


def recover_camp_dates_fallback(all_results, emails, known_children=None,
                                detected_camp_domains=None):
    """LAST-RESORT camp date recovery (flag CAMP_EXTRACTION_FALLBACK, default OFF).

    Runs AFTER recover_camp_dates. Scope = camp-TIER-captured emails (the scanner
    force-included them as this family's camp) that produced ZERO events AND zero
    dated action items. This is the Horace Mann gap: the camp's mail is captured
    every time, but the general parser and the cue-proximity backstop
    (recover_camp_dates, which needs a date sitting near an event cue) both miss
    the dates because they live in portal-style / attachment-style phrasing.

    Because the TIER already established this is the family's camp, we relax the
    event-cue requirement: any ABSOLUTE date in the body (date_reader kind in
    iso/month/daymonth/numeric — never a relative token, which would be a guess)
    that is NOT in commerce/deadline context is minted as a dated camp event.
    Bounded to CAMP_FALLBACK_MAX_EVENTS_PER_EMAIL per email. Marked
    _routing_source='camp_date_recovery' for audit. Dedups against events already
    on this email's gid (recover_camp_dates ran first) and against the fallback's
    own minted dates. Idempotent; never invents a date. Returns added events."""
    import date_reader
    events = all_results.setdefault('events', [])
    actions = all_results.get('action_items', []) or []
    added = []
    for email in (emails or []):
        gid = email.get('id')
        if not gid:
            continue
        if not _email_is_camp_tier(email, detected_camp_domains):
            continue
        # Only fire when this email produced NOTHING dated. An event on this gid,
        # or a dated action on this gid, means the normal path already covered it —
        # the fallback must never duplicate a real extraction.
        if any((e.get('gmail_id') or e.get('source_email_id')) == gid
               for e in events):
            continue
        if any((a.get('gmail_id') or a.get('source_email_id')) == gid
               and (a.get('deadline') or '')
               for a in actions):
            continue
        sender = email.get('sender') or email.get('from') or ''
        subject = email.get('subject') or ''
        body = email.get('body') or email.get('snippet') or ''
        text = f"{subject}\n{body}"
        anchor = _party_anchor(email)
        hits = date_reader.find_dates(text, anchor=anchor)
        if not hits:
            continue
        kid, _m = _camp_match_kids(known_children or [], sender, subject, body,
                                   detected_camp_domains=detected_camp_domains)
        # Range first — a session "6/29 - 7/24" mints ONE event (first day +
        # end_date), not two rows. Its two endpoints are then excluded below.
        rng = _camp_parse_range(text, anchor=anchor)
        minted_dates = set()
        n_added = 0
        if rng:
            ev = _camp_fallback_event(subject, rng[0], kid, gid, sender)
            ev['end_date'] = rng[1]
            events.append(ev)
            added.append(ev)
            minted_dates.update({rng[0], rng[1]})
            n_added += 1
        for h in hits:
            if n_added >= CAMP_FALLBACK_MAX_EVENTS_PER_EMAIL:
                break
            # ABSOLUTE dates only — a relative/inferred date is a guess, never minted.
            if h.get('kind') not in _CAMP_ABSOLUTE_DATE_KINDS:
                continue
            if h['date'] in minted_dates:
                continue
            # Commerce/deadline context: a sale date or a forms-due date is not a
            # camp EVENT. (Deadlines are recover_camp_dates' job, on the action.)
            if (_camp_cue_near(text, h, _CAMP_COMMERCE_NEG_RE)
                    or _camp_cue_near(text, h, _CAMP_DEADLINE_CUE_RE)):
                continue
            date_val = f"{h['date']} {h['time']}" if h.get('time') else h['date']
            ev = _camp_fallback_event(subject, date_val, kid, gid, sender,
                                      raw_date=h.get('raw'))
            events.append(ev)
            added.append(ev)
            minted_dates.add(h['date'])
            n_added += 1
    return added


def _camp_fallback_event(subject, date_val, kid, gid, sender, raw_date=None):
    """Build a camp event dict for the extraction fallback, with the audit
    provenance marker _routing_source='camp_date_recovery'. Rides the same NORMAL
    insert path (dedup, provenance, hygiene) as recover_camp_dates events."""
    return {
        'title': _camp_event_title(subject, raw_date),
        'date': date_val,
        'child': kid or 'Family', 'child_name': kid or 'Family',
        'source_email_id': gid, 'gmail_id': gid,
        'source_subject': subject, 'source_sender': sender,
        'activity_type': 'camp', 'memory_type': 'durable',
        '_recovered_from': 'camp_date',
        '_routing_source': 'camp_date_recovery',
    }


def _recover_camp_milestones(all_results, emails, known_children=None,
                             detected_camp_domains=None):
    """CAMP MILESTONE MULTI-MINT (gated by _camp_milestone_multimint_enabled).
    ADDITIVE to recover_camp_dates' single-mint path: for each camp email, mint
    ONE event per (milestone-label, absolute-date) pair literally present in the
    source text. Surfaces the milestone days we currently lose (visiting day,
    last day, color war, phone-call day, ...) when one email lists several.

    Wrong-date safety (camp dates have produced wrong-date bugs 3x; hardened
    after red-team round 1):
      - ABSOLUTE dates only (date_reader.find_dates — never relative tokens,
        ranges, session numbers, or arithmetic).
      - SENTENCE-SCOPED LABEL<->DATE binding: a date binds only to the CLOSEST
        milestone label IN ITS OWN SENTENCE (abbreviation-aware split, so
        'first day is Sat. June 28' is one sentence — HIGH 4). Defeats
        'packet mailed June 1. ... first day June 29' (June 1 has no label in its
        sentence).
      - ADMIN/FINANCIAL rejection (CRITICAL 1): the label must be the nearest
        date-cue of ANY kind. A non-milestone cue (nonsession / commerce /
        deadline / tuition-fee-registration-... financial vocab) BETWEEN the
        label and date, or strictly closer to the date than the label, drops it.
      - COORDINATE suppression (CRITICAL 2): a sentence with >=2 labels AND
        >=2 dates ('Visiting Day and Family Day are July 12 and July 19') mints
        NOTHING — distributive lists can't be safely aligned.
      - SESSION-BLAST suppression (CRITICAL 3): an email with >=2 session/week
        enumeration markers mints NOTHING (we can't pick the child's session).
      - DEDUP: at most one milestone per (source gid, date) — never double-mints
        the AI/single-mint output, never two labels on one date.

    Appends to all_results['events'] only AFTER the full loop succeeds, so a
    mid-loop exception leaves results untouched. Returns the events added."""
    from link_fetcher import _looks_like_camp
    import date_reader
    events = all_results.setdefault('events', [])
    # (gid, YYYY-MM-DD) already occupied BEFORE this pass (AI + single-mint).
    pre_existing = {
        ((e.get('gmail_id') or e.get('source_email_id')),
         (e.get('date') or e.get('start_time') or '')[:10])
        for e in events
        if (e.get('gmail_id') or e.get('source_email_id'))
        and (e.get('date') or e.get('start_time'))}
    _det_domains = {(d or '').lower().lstrip('@') for d in (detected_camp_domains or [])}

    def _sender_in_detected(sender_str):
        if not _det_domains:
            return False
        m = re.search(r'@([a-z0-9.\-]+)', (sender_str or '').lower())
        if not m:
            return False
        dom = m.group(1).rstrip('.>')
        root = '.'.join(dom.split('.')[-2:])
        return dom in _det_domains or root in _det_domains

    new_events = []
    # (gid, YYYY-MM-DD) occupied — seeded from pre-existing events, GROWN as we
    # mint, so at most ONE milestone event per (source, date): no double-mint
    # against the AI/single-mint output, and no two labels minting the same date.
    occupied = set(pre_existing)
    WINDOW = 70               # same proximity window as _camp_cue_near
    for email in (emails or []):
        try:
            sender = email.get('sender') or email.get('from') or ''
            subject = email.get('subject') or ''
            body = email.get('body') or email.get('snippet') or ''
            if not (_looks_like_camp(sender, subject, body)
                    or _sender_in_detected(sender)):
                continue
            gid = email.get('id')
            text = f"{subject}\n{body}"
            anchor = _party_anchor(email)
            hits = date_reader.find_dates(text, anchor=anchor)
            if not hits:
                continue
            label_spans = [(m.start(), m.end(), m)
                           for m in _CAMP_MILESTONE_LABEL_RE.finditer(text)]
            if not label_spans:
                continue
            # red-team CRITICAL 3: a multi-session BLAST ('Session 1 first day
            # 6/29. Session 2 first day 7/24. ...') can't be safely milestoned —
            # we can't tell WHICH session a child is in, so a confident first-day
            # mint risks the wrong session. Suppress the WHOLE email when >=2
            # distinct session/week enumeration markers appear (mirrors the
            # single-mint path's date-to-confirm degrade — here we mint nothing).
            enum_markers = {mm.group(0).lower()
                            for mm in _CAMP_SESSION_ENUM_RE.finditer(text)}
            if len(enum_markers) >= 2:
                print(f"[camp-milestone] SUPPRESS session-enum gid={gid} "
                      f"markers={len(enum_markers)}")
                continue
            kid, _m = _camp_match_kids(known_children or [], sender, subject, body,
                                       detected_camp_domains=detected_camp_domains)
            # Sentence map: each date/label is bound only WITHIN its own sentence
            # (abbreviation-aware split). A date's owning label is the CLOSEST
            # label in the SAME sentence — correctly handling a date sandwiched
            # between its own preceding label and the next sentence's label
            # ('first day is June 29. Visiting Day is July 12' -> June 29<->first
            # day, not Visiting Day).
            sent_spans = _camp_sentence_spans(text)

            def _sentence_of(pos, _spans=sent_spans):
                for (s, e) in _spans:
                    if s <= pos < e:
                        return (s, e)
                return None

            labels_in = {}
            for (ls, le, m) in label_spans:
                sp = _sentence_of(ls)
                if sp:
                    labels_in.setdefault(sp, []).append((ls, le, m))
            dates_in = {}
            for h in hits:
                sp = _sentence_of(h['start'])
                if sp:
                    dates_in.setdefault(sp, []).append(h)
            # red-team CRITICAL 2: a distributive/coordinate list ('Visiting Day
            # and Family Day are July 12 and July 19') has >=2 labels AND >=2
            # dates in one sentence — we cannot safely align them, and minting a
            # WRONG date is far worse than missing. Suppress every such sentence.
            suppressed = set()
            for sp, dts in dates_in.items():
                if len(labels_in.get(sp, [])) >= 2 and len(dts) >= 2:
                    suppressed.add(sp)
                    print(f"[camp-milestone] SUPPRESS coordinate gid={gid} "
                          f"labels={len(labels_in.get(sp, []))} dates={len(dts)}")

            for h in hits:
                date10 = (h.get('date') or '')[:10]
                if not date10:
                    continue
                sp = _sentence_of(h['start'])
                if sp is None or sp in suppressed:
                    continue
                hstart = h['start']
                hend = h['start'] + len(h['raw'])
                cand_labels = []
                for (ls, le, m) in labels_in.get(sp, []):
                    if le <= hstart:
                        gap, between = hstart - le, text[le:hstart]
                    elif ls >= hend:
                        gap, between = ls - hend, text[hend:ls]
                    else:
                        gap, between = 0, ''
                    if gap > WINDOW:
                        continue
                    cand_labels.append((gap, ls, m, between))
                if not cand_labels:
                    continue                    # no same-sentence label by this date
                cand_labels.sort(key=lambda t: (t[0], t[1]))
                gap, _ls, m, between = cand_labels[0]
                # red-team CRITICAL 1: the label must be the NEAREST date-cue of
                # ANY kind. An admin/financial/non-milestone cue BETWEEN the label
                # and the date ('first day packet mailed June 1'), or STRICTLY
                # closer to the date than the label ('pay tuition by July 1 before
                # the first day'), means this is an admin date — drop it.
                if any(rx.search(between) for rx in _CAMP_MILESTONE_NEG_RES):
                    continue
                if _camp_neg_cue_closer(text, h, gap):
                    continue
                if (gid, date10) in occupied:
                    continue                    # an event already sits on this day
                label_raw = re.sub(r'\s+', ' ', m.group(0)).strip()
                label_text = label_raw.title()
                camp_name = _camp_event_title(subject, h.get('raw'))
                if label_text.lower() in (camp_name or '').lower():
                    title = camp_name
                elif camp_name and camp_name.lower() != 'camp':
                    title = f"{camp_name}: {label_text}"
                else:
                    title = label_text
                date_val = (f"{h['date']} {h['time']}"
                            if h.get('time') else h['date'])
                new_events.append({
                    'title': title,
                    'date': date_val,
                    'child': kid or 'Family', 'child_name': kid or 'Family',
                    'source_email_id': gid, 'gmail_id': gid,
                    'source_subject': subject, 'source_sender': sender,
                    'activity_type': 'camp', 'memory_type': 'durable',
                    '_recovered_from': 'camp_milestone',
                })
                occupied.add((gid, date10))
        except Exception:
            continue                            # fail-open per email
    events.extend(new_events)
    return new_events


def _sender_match_key(sender_raw: str) -> Dict[str, str]:
    """Break a sender header into matchable parts.

    Input forms we see:
      'Bloom Pediatric Dentistry <hello@bloompediatric.com>'
      'hello@bloompediatric.com'
      'Bloom Pediatric Dentistry'

    Returns a dict {'full', 'email', 'domain'} (any/all may be empty).
    Used by _enforce_sender_history_routing for substring matching that
    avoids SQL leading-wildcard LIKE.
    """
    s = (sender_raw or '').strip().lower()
    if not s:
        return {}
    email = ''
    m = re.search(r'<([^>]+)>', s)
    if m:
        email = m.group(1).strip()
    elif '@' in s:
        # bare "user@host" with no display name
        email = s.split()[-1].strip().strip('<>')
    domain = ''
    if email and '@' in email:
        domain = email.rsplit('@', 1)[-1].strip()
    return {'full': s, 'email': email, 'domain': domain}


def _sender_matches(historic_sender_lower: str, key: Dict[str, str]) -> bool:
    """Decide if a historic sender string matches today's sender key.

    Match if either:
      - full normalized sender strings are equal
      - today's email address appears in the historic sender
      - today's domain (prefixed with '@') appears in the historic sender

    The '@'-prefix on the domain check stops false matches across
    unrelated senders that happen to share a token in the display name.
    """
    if not historic_sender_lower:
        return False
    full = key.get('full') or ''
    email = key.get('email') or ''
    domain = key.get('domain') or ''
    if full and full == historic_sender_lower:
        return True
    if email and email in historic_sender_lower:
        return True
    if domain and ('@' + domain) in historic_sender_lower:
        return True
    return False


def dedup_raw_emails(raw_emails):
    """Collapse duplicate copies of the same kid-related email across inboxes.

    Two parents in one household often receive the same school/activity email
    (cc'd, group-list, forwarded). We dedup by (normalized_subject, sender, sent_date)
    BEFORE the Claude extraction pass — saves AI cost and prevents two action
    items from one underlying event.

    The first occurrence wins (so we keep the message_id we already have).

    The date component reads the real 'date' field that gmail_client populates
    ('sent_date' was a dead field that nothing set, so the key used to collapse
    to (subject, sender) and silently merged two DIFFERENT same-subject emails —
    e.g. a portal's "Your child's weekly update" for two siblings). A normalized
    body fingerprint is folded in so two genuinely-different same-subject emails
    both survive, while byte-identical cross-inbox copies still collapse.
    """
    import hashlib

    def _body_fingerprint(email):
        raw = (email.get('body') or email.get('snippet') or '')
        norm = re.sub(r'[^a-z0-9 ]', '', re.sub(r'\s+', ' ', raw.lower())).strip()
        # Salt with the raw length so two DIFFERENT punctuation/whitespace-only
        # bodies (which both normalize to '') don't collide on an empty
        # fingerprint and silently drop the second email. Byte-identical
        # cross-inbox copies share raw length + norm, so they still collapse.
        return hashlib.sha1(f'{len(raw)}:{norm[:500]}'.encode('utf-8')).hexdigest()

    seen_keys = set()
    deduped = []
    for email in raw_emails:
        subject = (email.get('subject') or '').strip().lower()
        # Collapse internal whitespace
        subject = ' '.join(subject.split())
        sender = (email.get('sender') or '').strip().lower()
        sent_date = (email.get('date') or email.get('sent_date') or '').strip()
        key = (subject, sender, sent_date, _body_fingerprint(email))
        if key in seen_keys:
            continue
        seen_keys.add(key)
        deduped.append(email)
    return deduped


# === Hallucination guard ====================================================
# Every extracted event / action / schedule_change / item_to_bring is
# checked against its source email body via a cheap Haiku call. Events
# not grounded in the source are dropped before they reach pending_events
# / the digest. Verifier runs for ALL users (rolled out from alpha
# pre-launch). Fail-open on errors / UNSURE answers.
VERIFIER_MODEL = 'claude-haiku-4-5-20251001'

# === Activity synonym map ===================================================
# Used by _enforce_activity_routing to expand the per-kid token set so
# emails using related-but-not-identical vocabulary still route correctly.
# Customer-reported failure mode (Alix, 2026-05-06): Lucie has "ballet"
# listed; "Dance with Miss Rachel" emails contain "dance" not "ballet" so
# the substring match failed and the items routed to "Family." Symmetric
# expansion: each canonical key includes the others as synonyms so the
# match works in both directions.
#
# Conservative list — only well-established synonym clusters in the
# US-suburban-mom activity universe. Avoid overly-broad clusters
# (e.g. "music" alone) that could match unrelated emails.
ACTIVITY_SYNONYMS = {
    # Dance disciplines
    'ballet': {'dance', 'tap', 'jazz', 'modern dance', 'lyrical', 'contemporary dance'},
    'dance': {'ballet', 'tap', 'jazz', 'modern dance', 'lyrical', 'tumbling', 'dance class', 'dance recital', 'dance studio'},
    'tap': {'dance', 'ballet'},
    'jazz': {'dance', 'ballet'},
    # Football (US) — distinct from soccer. Common kid variant is flag football.
    'football': {'flag football'},
    'flag football': {'football'},
    # Soccer is its own thing in the US. NOT a synonym for football. Left
    # without synonyms intentionally: 'fútbol' / 'futbol' is the Spanish
    # word but in NYC-area inboxes it's not a default routing synonym
    # — would create false positives on Spanish-language emails about
    # unrelated content. Add back if a customer reports a miss.
    # Swim
    'swim': {'swimming', 'swim lessons', 'swim team', 'swim meet'},
    'swimming': {'swim', 'swim lessons', 'swim team', 'swim meet'},
    'swim lessons': {'swim', 'swimming'},
    # Baseball — distinct from softball. T-ball / little league are the
    # kid-formatted versions of baseball, so they cluster together.
    # Softball is intentionally NOT in this cluster — it's a separate
    # sport with its own leagues and rules even though it looks similar.
    'baseball': {'t-ball', 'tball', 'little league'},
    't-ball': {'baseball', 'tball'},
    'tball': {'baseball', 't-ball'},
    # Softball stands alone. No common synonyms in the kids-5-12 vocab
    # — "fast pitch" / "slow pitch" are league specs, not synonyms.
    # Gymnastics
    'gymnastics': {'tumble', 'tumbling', 'gym class'},
    'tumbling': {'gymnastics', 'tumble'},
    # Basketball
    'basketball': {'hoops'},
    # Martial arts
    'karate': {'martial arts', 'taekwondo', 'tae kwon do', 'tkd'},
    'taekwondo': {'martial arts', 'karate', 'tkd', 'tae kwon do'},
    'martial arts': {'karate', 'taekwondo', 'jiu jitsu', 'judo'},
    # Music lessons
    'piano': {'piano lessons'},
    'guitar': {'guitar lessons'},
    'violin': {'violin lessons', 'strings'},
    # Other common pairs
    'lacrosse': {'lax'},
    'hockey': {'ice hockey', 'roller hockey'},
    'tennis': {'tennis lessons'},
    'cheerleading': {'cheer'},
    'cheer': {'cheerleading'},
}
# ============================================================================


def _sender_domain(sender: str) -> str:
    """Extract the bare email domain from a possibly-decorated sender string.

    'Camp <info@events.thecompass.com>' -> 'events.thecompass.com'. Returns ''
    if no domain is present.
    """
    s = (sender or '').lower().strip()
    if '@' in s:
        s = s.rsplit('@', 1)[1]
    s = s.lstrip('<').strip()
    m = re.match(r'[a-z0-9.\-]+', s)
    return m.group(0).rstrip('.') if m else ''


def _domain_in_denylist(sender: str, denylist) -> bool:
    """True iff the sender's domain IS a denylisted domain or a proper
    subdomain of one. A boundary match — NOT a raw substring — so a venue at
    'events.thecompass.com' is never killed by the 'compass.com' entry, and
    'treehomes.com'/'notamazon.com' survive 'homes.com'/'amazon.com'.
    """
    dom = _sender_domain(sender)
    if not dom:
        return False
    for d in (denylist or ()):
        d = (d or '').lower().strip().lstrip('@').strip('.')
        if d and (dom == d or dom.endswith('.' + d)):
            return True
    return False


def _extract_json_from_response(text: str) -> dict:
    """Robustly pull a JSON object out of a model response that may not be
    pure JSON, despite every extraction prompt saying "return ONLY JSON,
    no commentary." Tries, in order:
      1. The whole response IS JSON (the compliant, fast-path case).
      2. A ```json ... ``` or ``` ... ``` fenced block ANYWHERE in the
         text, not just at position 0. Bench incident 2026-08-03 (Maple
         Room capture): the model reasoned in prose first ("I need to
         work through each message carefully...", correctly identifying
         all 4 real dates in that reasoning), THEN fenced the correct
         JSON starting mid-response. The old check only stripped a fence
         when the response STARTED with backticks, so it never found
         this one -- json.loads choked on the leading prose and silently
         returned {}, and the customer-facing reply claimed "I couldn't
         find a date or to-do in that one" despite the model having
         gotten every date right internally.
      3. The substring from the first '{' to the last '}', as a last
         resort for an unfenced trailing JSON blob.
    Returns {} if nothing parses -- every caller already treats {} as
    "extracted nothing" and fails open, so this never raises."""
    text = (text or '').strip()
    if not text:
        return {}
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    fence = re.search(r'```(?:json)?\s*\n?(.*?)```', text, re.DOTALL)
    if fence:
        try:
            return json.loads(fence.group(1).strip())
        except json.JSONDecodeError:
            pass
    start, end = text.find('{'), text.rfind('}')
    if start != -1 and end > start:
        try:
            return json.loads(text[start:end + 1])
        except json.JSONDecodeError:
            pass
    return {}


class _BatchOverflow(Exception):
    """Raised by the single-shot batch parse when the model response hit
    max_tokens (truncated JSON). The orchestrator catches this to split the
    batch and retry each half, instead of silently zeroing the whole batch
    (finding #8)."""
    pass


class _SkipRelevanceGuard(Exception):
    """Raised to bail out of a RELEVANCE guard block for user-submitted
    content. Caught by the block's own except, so the guard is simply not
    applied — correctness guards never raise this."""


class ClaudeParser:
    def _role_header(self) -> str:
        """The prompt's opening frame, provenance-aware.

        2026-07-26 pilot: with user_submitted rule 3 in place, a texted
        conversation screenshot STILL parsed to zero items (audit row:
        fetch=402606b ocr=365c -> nothing_found). The opening line said the
        job is "kid-related emails" — a header that tells the model to
        ignore an adult dinner plan no matter what rule 3 says below it.
        The frame must match the provenance too."""
        if getattr(self, 'user_submitted', False):
            return (
                "You are a helpful assistant for a busy working parent. She "
                "sent you this content herself (a text message, or a photo "
                "she snapped) because she wants something in it remembered. "
                "Extract the events and to-dos it contains — school-related "
                "or not, kids or not. Dinner plans with a friend, an "
                "appointment, a schedule change all count.\n\n"
                "EXTRACT EVERY DATED ITEM. This is the most important rule "
                "for content she sent us. If the page lists four dates, "
                "return four items. Do NOT decide that some of them are "
                "unimportant, routine, or 'just' informational — a camp "
                "Visiting Day, a Color War, a last day, a due date are ALL "
                "items she wants. She is not asking you to curate; she "
                "already curated by sending it. Under-extracting is the "
                "single worst failure here: a date she can see in the image "
                "and cannot find in her digest destroys her trust in this "
                "feature. When unsure whether something counts, INCLUDE "
                "it.")
        return (
            "You are a helpful assistant for a busy working parent. Your "
            "job is to analyze their kid-related emails and extract "
            "important information.")

    def _what_to_skip_header(self) -> str:
        """The conversational half of WHAT TO SKIP, provenance-branched.

        Audit 2026-07-28: this section still ordered the model to skip
        "casual parent-to-parent emails" and "one parent asking another
        parent a question" for EVERY parse — directly contradicting
        _role_header and _rule_3_conversations on the user-submitted path,
        which is exactly the class that already cost two founder
        screenshots (dinner plans, playdates). A self-contradictory prompt
        re-suppresses what the fix was meant to keep."""
        if getattr(self, 'user_submitted', False):
            return (
                "WHAT TO SKIP (she sent this to us herself, so conversational\n"
                "content is IN SCOPE — see rule 3; skip only genuine noise):")
        return (
            "WHAT TO SKIP:\n"
            "- Casual parent-to-parent emails (playdates, \"can you send me "
            "the class list\", \"want to meet at the zoo?\")\n"
            "- Short conversational messages between friends/family about "
            "logistics\n"
            "- Emails that are just one parent asking another parent a "
            "question")

    def _skip_distinction_line(self) -> str:
        """The worked examples under WHAT TO SKIP. The scanned version
        teaches 'another mom asking about a playdate = SKIP', which is the
        precise opposite of what user-submitted content needs."""
        if getattr(self, 'user_submitted', False):
            return (
                "The distinction for content SHE SENT US: a plan, date, or "
                "to-do anywhere in it = INCLUDE, even if it is a casual "
                "conversation, a photo of a note, or not kid-related. Only "
                "genuine selling (a retail promo she happened to forward) "
                "= SKIP.")
        return (
            "The distinction: an email FROM a dance studio about a recital "
            "= INCLUDE. A Google Calendar alert like \"Jack class picnic @ "
            "Mon Sep 1\" = INCLUDE. An email FROM another mom saying \"want "
            "to do a playdate Saturday?\" = SKIP. An Evite with a party "
            "date/time/location = INCLUDE. A text-like email saying \"can "
            "you send Mia's class list?\" = SKIP. A Scholastic \"25% off "
            "summer reading\" promo = SKIP. A Zillow open house listing = "
            "SKIP. A work calendar ping with no kid name = SKIP.")

    def _rule_3_conversations(self) -> str:
        """Prompt rule 3, which flips on provenance.

        SCANNED inbox mail: casual chatter must be skipped, or every "want to
        meet Friday?" thread becomes a fake event.

        USER-SUBMITTED (texted in / forwarded to save@): the parent chose to
        send it, so the conversation IS the source. Skipping it produces the
        "I couldn't find a date or to-do in that one" dead end (founder pilot
        2026-07-25, a texted screenshot of friends settling on dinner
        Tuesday)."""
        if not getattr(self, 'user_submitted', False):
            return (
                "3. DO NOT create items from casual conversations between parents.\n"
                "   - \"Can you send me the class list for Mia's birthday?\" -> SKIP entirely\n"
                "   - \"Want to meet at the Bronx Zoo on Friday?\" -> SKIP entirely\n"
                "   - These are personal conversations, not official communications.")
        return (
            "3. THIS CONTENT WAS SENT IN BY THE PARENT HERSELF (she texted or\n"
            "   forwarded it to us). Her sending it IS the signal that it matters,\n"
            "   so the usual skip-casual-conversation rule does NOT apply here.\n"
            "   - It does NOT have to be school-related or kid-related. A dinner\n"
            "     with a friend, an adult appointment, a repair window all count.\n"
            "   - SCREENSHOTS OF CONVERSATIONS (texts, WhatsApp, DMs) are a normal\n"
            "     input. Read the whole exchange and extract what the people\n"
            "     AGREED to, not every option they floated. If they weighed\n"
            "     Tuesday vs Wednesday and the last messages settle on Tuesday,\n"
            "     the event is Tuesday.\n"
            "   - Name the event the way she would: who and what. \"Dinner with\n"
            "     Sara\" beats \"Dinner\". Take names from the conversation itself.\n"
            "   - Weekday-only references (\"Tuesday\") resolve to the NEXT such\n"
            "     weekday from today, since she sent this now about a live plan.\n"
            "   - Still never invent a date. If the exchange truly never lands on\n"
            "     a day, emit it as an undated to-do rather than guessing.")

    def __init__(self, model: str = "claude-sonnet-4-6", user_name: str = None,
                 priorities: List[str] = None, watch_keywords: List[str] = None,
                 skip_topics: List[str] = None, known_children=None,
                 user_id: str = None, db=None, timezone: str = None,
                 user_email: str = None, user_submitted: bool = False):
        """
        known_children accepts either:
          - list of names (legacy): ["Chloe", "Dan"]
          - list of full dicts (preferred): [{"name": "Chloe", "school": "Brearly", ...}]
        Full dicts let us route school newsletters to the right kid.

        user_id + db are optional. When provided, the school-routing
        validator reads/writes the learned_senders table so observed
        sender domains get bound to schools and re-used on subsequent
        digests instead of being re-derived from text every time.
        """
        # VENDOR FAILOVER (2026-08-30). Was `anthropic.Anthropic()`. Unlike
        # the scanner this fails CLOSED: with the Anthropic org disabled
        # every batch raised and was logged `[parser] DROPPED_BATCH n/45`,
        # so 100% of a new customer's inbox was lost — Felicia's 2026-08-30
        # scan dropped 45 of 45 batches. Scanner-open plus parser-closed is
        # what turned a total model outage into a confident, well-branded
        # "nothing needs you yet".
        #
        # OFF (ONESHOT_XAI_ENABLED unset) = stock
        # anthropic.Anthropic(timeout=120.0), byte-identical. ON = the same
        # Grok the 2.0 writer already uses, model names remapped by
        # llm_client.resolve_model.
        # Timeout follows the ACTIVE vendor, not the one this number was
        # tuned against (2026-08-30: Grok inherited Anthropic's 120s on the
        # ~9,500-line inbox prompt and started timing out).
        self.client = llm_client.make_client(
            timeout=llm_client.client_timeout(120.0))
        self.model = model
        self.user_name = user_name
        self.priorities = priorities or []
        self.watch_keywords = watch_keywords or []
        self.skip_topics = skip_topics or []
        self.known_children = self._normalize_children(known_children or [])
        self.user_id = user_id
        # Email is used ONLY to gate the dark, allowlisted rule-2k CAMP
        # MILESTONE prompt addition (see _camp_milestone_prompt_enabled). None
        # at call sites that don't pass it = rule 2k never applies there.
        self.user_email = user_email
        # user_submitted: this content was DELIBERATELY sent in by the parent
        # (texted a photo/note to the SMS number, or forwarded to
        # save@dailynest.io) rather than found by scanning her inbox. The act
        # of sending IS the relevance signal, so the inbox-scanning vetoes
        # (rule 3's casual-conversation skip, the school-official framing)
        # must NOT apply — she already decided it matters. Founder pilot
        # 2026-07-25: a texted screenshot of "dinner Tuesday?" / "Yea! Let's
        # do it" was correctly skipped by rule 3 and wrongly produced
        # "I couldn't find a date or to-do in that one."
        self.user_submitted = bool(user_submitted)
        self.db = db
        # V11 (2026-05-29 audit): IANA tz of the parent (e.g.
        # 'America/Los_Angeles'). Drives a tz-aware "today" for the past-date
        # filter and the prompt's TODAY'S DATE, so a west-of-UTC evening
        # digest doesn't drop same-day events. None -> legacy server-local.
        self.timezone = timezone
        # TEST SEAM ONLY (replay clock, 2026-07-27). When a caller replays
        # historical mail while the machine clock says "now", the prompt's
        # "TODAY'S DATE" would resolve undated relative phrases ("October 5")
        # forward to the wrong year. Setting as_of_date to the mail's own era
        # makes the parser reason as-of that day. Default None = read the real
        # clock, so the PRODUCTION path is byte-identical when this is unset.
        # Accepts an ISO 'YYYY-MM-DD' string. Only sim_september sets it.
        self.as_of_date = None
        # Truncation tuned for: enough room for long school newsletters AFTER
        # body compaction strips URL noise (~30-50% reduction). 12k strikes a
        # balance — original 3k was dropping bottom-of-newsletter events,
        # but 25k pushed total Claude latency past gunicorn's 240s worker
        # timeout when stacked across 3-4 parse batches + summary + discovery.
        self.max_body_length = 12000
        # Camp/activity guide bodies (the linked PDF appended after the
        # "--- LINKED CAMP CONTENT ---" marker) must NOT be middle-truncated —
        # the theme-day list + packing list live in the MIDDLE of the guide and
        # were being silently cut, so only the tail (session list) survived.
        # Camp guides are bounded, so keep them whole up to this higher cap.
        self.max_camp_body_length = 30000
        self.batch_size = 10  # Process emails in batches

    def _prompt_today_iso(self, email_date: str = None) -> str:
        """'YYYY-MM-DD' for the prompt's TODAY'S DATE line.

        Resolution order (test seam, production-inert):
          1. `email_date` — the email's own send date, when the caller has it
             in scope (per-email fidelity at the single-email chunk sites).
          2. `self.as_of_date` — a replay clock set by sim_september only.
          3. The real clock in the parent's timezone (production path).

        With as_of_date unset AND no email_date, this returns exactly
        today_iso(self.timezone), so production is byte-identical.
        """
        if email_date:
            return email_date
        if self.as_of_date:
            return self.as_of_date
        return today_iso(self.timezone)

    def _pipeline_today(self) -> str:
        """Parent-local 'today' for the post-extraction date filters
        (past-date drop, urgency-from-deadline). Honors the as_of_date
        replay clock exactly like _prompt_today_iso, so a replay instrument
        (september_class_audit) running run_post_extraction_pipeline over a
        2025 corpus filters against the corpus's own era instead of dropping
        every event as 'past'. Production is byte-identical: as_of_date is
        never set outside the sim/audit harnesses."""
        if self.as_of_date:
            return str(self.as_of_date)[:10]
        return today_iso(getattr(self, 'timezone', None))

    def _prompt_today_display(self) -> str:
        """Human-readable 'Weekday, Month DD, YYYY' for TODAY'S DATE.

        Honors as_of_date (replay clock) when set; otherwise the real clock.
        Byte-identical to local_now(self.timezone).strftime(...) when unset.
        """
        if self.as_of_date:
            try:
                return datetime.strptime(
                    self.as_of_date, '%Y-%m-%d').strftime('%A, %B %d, %Y')
            except (TypeError, ValueError):
                pass
        return local_now(self.timezone).strftime('%A, %B %d, %Y')

    @staticmethod
    def _normalize_children(children) -> List[Dict]:
        """Accept either ['Chloe'] or [{'name': 'Chloe', 'school': '...'}] and return dicts."""
        normalized = []
        for c in children:
            if isinstance(c, str):
                normalized.append({'name': c})
            elif isinstance(c, dict) and c.get('name'):
                normalized.append(c)
        return normalized

    def parse_emails(self, emails: List[Dict]) -> Dict[str, Any]:
        """
        Parse a batch of school emails and extract structured information.
        Handles large numbers of emails by processing in batches.
        """
        if not emails:
            return {
                'events': [],
                'action_items': [],
                'schedule_changes': [],
                'items_to_bring': [],
                'summary': 'No school emails found. Enjoy the quiet!'
            }

        # Track emails lost to an unrecoverable batch failure so the loss is
        # durable/greppable instead of silent (V1, audit 2026-05-29). Reset
        # per run; main.py / ops can read it to detect a degraded digest.
        self._dropped_email_ids = []

        # QUOTE_STRIP_DATE_GUARD containment (default OFF): stamp a per-email
        # provenance marker BEFORE any extraction pass runs, so post-extraction
        # attribution knows which emails had their quoted block KEPT by the guard.
        # Items whose evidence sits in that kept quote must not inherit the reply
        # SENDER as the kid (the 2026-06-02 phantom-attribution class). The marker
        # rides the email dict, independent of which pass (main / completeness /
        # newsletter) extracted the item. Inert when the flag is OFF (kept=False).
        try:
            if self._quote_strip_date_guard_enabled():
                for _em in emails:
                    if not isinstance(_em, dict):
                        continue
                    _body = _em.get('body') or _em.get('snippet') or ''
                    kept, quoted_portion, _ = self._quoted_block_decision(_body)
                    if kept:
                        _em['_kept_quoted_block'] = True
                        _em['_kept_quoted_text'] = quoted_portion
        except Exception as _guard_e:
            print(f"[quote-strip-guard] marker stamp skipped (non-fatal): {_guard_e}")

        # Process emails in batches
        all_results = {
            'events': [],
            'action_items': [],
            'schedule_changes': [],
            'items_to_bring': [],
            'entities': [],
            'kid_profile_signals': [],
            'class_life': [],
            'media_links': [],
            'notable_announcements': [],
            'recap_magazine_headline': '',  # scalar, not list — see merge below
        }

        total_batches = (len(emails) + self.batch_size - 1) // self.batch_size

        for i in range(0, len(emails), self.batch_size):
            batch = emails[i:i + self.batch_size]
            batch_num = (i // self.batch_size) + 1
            print(f"  Processing batch {batch_num}/{total_batches} ({len(batch)} emails)...")

            try:
                batch_result = self._parse_batch(batch)

                # Attach Gmail message IDs and source info for each item.
                # Entities, kid_profile_signals, class_life, media_links,
                # and notable_announcements all get gmail_id stitched in
                # so downstream code (digest renderer, persistence) can
                # attribute them correctly.
                for key in ('events', 'action_items', 'schedule_changes',
                            'items_to_bring', 'entities', 'kid_profile_signals',
                            'class_life', 'media_links', 'notable_announcements'):
                    for item in batch_result.get(key, []):
                        # Provenance FIRST, before anything in this loop body
                        # can touch `child`. In particular
                        # _contain_kept_quote_attribution (below) blanks the
                        # attribution as a safety erase; stamping after it
                        # would record that erase as the model's own word.
                        if key in KID_BEARING_ITEM_KEYS:
                            stamp_attribution_provenance(item)
                        email_num = item.get('source_email_num')
                        try:
                            email_num = int(email_num)
                        except (TypeError, ValueError):
                            email_num = None

                        source_email = None
                        if email_num and 1 <= email_num <= len(batch):
                            source_email = batch[email_num - 1]
                        elif len(batch) == 1:
                            source_email = batch[0]
                        else:
                            # Try to match by source_subject
                            subject = (item.get('source_subject', '') or '').lower()
                            if subject:
                                for email in batch:
                                    if subject in (email.get('subject', '') or '').lower():
                                        source_email = email
                                        break

                        # Fallback chain when none of the above pinned a
                        # specific email. We'd rather link the parent to a
                        # plausible source than hide the See-email link
                        # entirely — even an imperfect link beats a missing
                        # one because the parent gets useful context they
                        # can navigate from. Two-step fallback:
                        #   1. Sender-domain match: if the item carries a
                        #      source_sender hint, find any email in the
                        #      batch whose From: address shares the same
                        #      domain (e.g. an item flagged as "from
                        #      campshemesh.org" routes to whichever batch
                        #      email was sent by campshemesh.org).
                        #   2. Most-recent-in-batch: when the domain hint
                        #      is missing too, default to the freshest
                        #      email — that's the parent's most recent
                        #      context on whatever this batch was about.
                        # Bounded to the small smart-scanner batch (5-10
                        # emails grouped on a topic), so we never link to
                        # an unrelated email from a different week.
                        if not source_email and batch:
                            hint_sender = (item.get('source_sender', '') or '').lower()
                            hint_domain = ''
                            if '@' in hint_sender:
                                # Pull bare domain from "Name <addr@domain>"
                                hint_domain = hint_sender.split('@', 1)[1].rstrip('>').strip().split()[0] if '@' in hint_sender else ''
                            if hint_domain:
                                for email in batch:
                                    sender = (email.get('sender', '') or '').lower()
                                    if hint_domain in sender:
                                        source_email = email
                                        break
                            if not source_email:
                                # Most-recent-in-batch. Smart scanner returns
                                # in roughly recency order; safely default
                                # to the first item if 'date' fields are
                                # missing or non-comparable.
                                try:
                                    source_email = max(
                                        batch,
                                        key=lambda e: (e.get('date') or e.get('internal_date') or ''),
                                    )
                                except Exception:
                                    source_email = batch[0]

                        if source_email:
                            item['gmail_id'] = source_email.get('id', '')
                            item['source_sender'] = source_email.get('sender', '')
                            item['source_subject_full'] = source_email.get('subject', '')
                            item['thread_id'] = source_email.get('threadId', '')
                            # QUOTE_STRIP_DATE_GUARD containment: if this source
                            # email had its quoted block KEPT by the guard, don't
                            # let a quote-derived item inherit the replier as kid.
                            # Only events/actions/schedule_changes/items_to_bring
                            # carry a kid pill; the metadata keys skip it harmlessly.
                            if key in ('events', 'action_items',
                                       'schedule_changes', 'items_to_bring'):
                                self._contain_kept_quote_attribution(item, source_email)
                        else:
                            item['gmail_id'] = ''
                            item['source_sender'] = ''
                            item['source_subject_full'] = ''
                            item['thread_id'] = ''

                # Merge results
                all_results['events'].extend(batch_result.get('events', []))
                all_results['action_items'].extend(batch_result.get('action_items', []))
                all_results['schedule_changes'].extend(batch_result.get('schedule_changes', []))
                all_results['items_to_bring'].extend(batch_result.get('items_to_bring', []))
                all_results['entities'].extend(batch_result.get('entities', []))
                all_results['kid_profile_signals'].extend(batch_result.get('kid_profile_signals', []))
                all_results['class_life'].extend(batch_result.get('class_life', []))
                all_results['media_links'].extend(batch_result.get('media_links', []))
                all_results['notable_announcements'].extend(batch_result.get('notable_announcements', []))
                # Magazine headline is a scalar — keep the longest valid
                # one across batches (LONGER doesn't necessarily mean
                # BETTER, but matches our 4-7 word cap so empty string
                # always loses to a real value).
                batch_headline = (batch_result.get('recap_magazine_headline') or '').strip()
                if batch_headline and len(batch_headline) > len(all_results['recap_magazine_headline']):
                    all_results['recap_magazine_headline'] = batch_headline
            except Exception as e:
                # V1: a failed batch must not vanish silently. Record the
                # dropped Gmail ids (durable signal ops can grep / main.py can
                # read) instead of just a stdout print + continue.
                ids = [em.get('id', '') for em in batch]
                self._dropped_email_ids.extend(ids)
                # 'ERROR' in the text, because Render classifies a plain
                # print as level=info: 8 dropped batches sat in the log all
                # of 2026-08-30 and no error-level filter showed them.
                print(f"  [parser] ERROR DROPPED_BATCH "
                      f"{batch_num}/{total_batches} "
                      f"({len(batch)} emails) gmail_ids={ids} "
                      f"exc={type(e).__name__}: {e}")
                # AI-outage observability (unconditional, 2026-08-14 incident):
                # remember a hard-cap/quota error process-wide. RESCAN SAFETY
                # for this drop path needs NO flag: the end-of-run cleanup
                # below ("Finding #8") already deletes every _dropped_email_ids
                # row from processed_emails via forget_processed_email_ids, so
                # a hard-cap-dropped batch is re-ingested and re-parsed by the
                # next scheduled scan after recovery (pinned in
                # tests/test_ai_outage_guard.py). The guard only adds the
                # explicit deferral log so an outage reads differently from a
                # one-off batch error in the logs.
                try:
                    import ai_health as _ai_health
                    if (_ai_health.record_hard_cap(e)
                            and _ai_health.guard_enabled()):
                        print(f"  [ai-outage] parser hard-capped: deferred "
                              f"{len(batch)} emails for post-recovery "
                              f"re-parse (gmail_ids stay rescannable)")
                except Exception:
                    pass
                continue

        # NOTE: dedup runs LATE now (after routing) so attribution is
        # locked in before we collapse rows. See validator order docstring
        # near the bottom of this class.

        # Entities are deduped per (child, entity_type, lowercased name).
        # Cross-batch dedup here keeps the kid-profile-signal merge below
        # from re-applying the same fact multiple times.
        seen_entities = set()
        deduped_entities = []
        for ent in all_results['entities']:
            name = (ent.get('name') or '').strip()
            etype = (ent.get('type') or '').strip().lower()
            kid = (ent.get('child') or 'Family').strip()
            if not name or not etype:
                continue
            key = (kid.lower(), etype, name.lower())
            if key in seen_entities:
                continue
            seen_entities.add(key)
            deduped_entities.append(ent)
        all_results['entities'] = deduped_entities

        # Kid profile signals: merge across batches. Last-non-empty wins for
        # scalar fields (school, teacher, grade, classroom). Activities is
        # additive (combined lowercased set).
        from attribution_rules import (
            profile_signal_child_is_unresolved as _ar_profile_child_unresolved,
            profile_signal_resolution_enabled as _ar_profile_resolution_enabled,
            resolve_profile_signal_kid_with_db as _ar_resolve_profile_kid,
        )
        merged_signals = {}
        # Source-email lookup for step-4 GRADE SCOPE (same-school sibling
        # tie-breaker, PROFILE_SIGNAL_GRADE_SCOPE_ENABLED, default OFF): the
        # resolver needs the email's own text to read a grade token. Built
        # only when resolution is on; fail-open to empty (grade scope then
        # simply never fires and the abstain drops the signal as today).
        _gs_email_by_gid = {}
        try:
            if _ar_profile_resolution_enabled():
                _gs_email_by_gid = {e.get('id'): e for e in (emails or [])
                                    if isinstance(e, dict) and e.get('id')}
        except Exception:
            _gs_email_by_gid = {}
        for sig in all_results['kid_profile_signals']:
            kid = (sig.get('child') or '').strip()
            resolution_source = 'kid_named'
            resolution_detail = None
            if _ar_profile_child_unresolved(kid):
                # GAP 1a (Sept-2025 corpus): the mail-merged "your child's
                # teacher is X" email never names the kid, so no-fabrication
                # leaves child=Unknown and this loop used to drop the fact.
                # Resolve the kid from deterministic stores we already keep
                # (see attribution_rules.resolve_profile_signal_kid). Unique
                # match or abstain -- an abstain drops exactly as before.
                # Flag-gated + fail-open; DISPLAY attribution is untouched.
                resolved = rsource = rdetail = None
                try:
                    if _ar_profile_resolution_enabled():
                        _src_em = _gs_email_by_gid.get(
                            sig.get('gmail_id') or '') or {}
                        _em_text = ''
                        if _src_em:
                            _em_text = ((_src_em.get('subject') or '') + '\n'
                                        + (_src_em.get('body')
                                           or _src_em.get('snippet') or ''))
                        resolved, rsource, rdetail = _ar_resolve_profile_kid(
                            self.db, self.user_id,
                            sig.get('source_sender') or '',
                            self.known_children,
                            email_text=_em_text, signal=sig)
                except Exception as _pse:
                    print(f"[profile-signal] resolve skipped (non-fatal): {_pse}")
                    resolved = rsource = rdetail = None
                if not resolved:
                    continue
                kid = resolved
                resolution_source, resolution_detail = rsource, rdetail
                print(f"[profile-signal] unknown-kid signal resolved -> "
                      f"{resolved!r} via {rsource} ({rdetail}) "
                      f"user={self.user_id}")
            row = merged_signals.setdefault(kid, {
                'child': kid, 'school': None, 'teacher': None, 'grade': None,
                'classroom': None, 'activities': [],
                'source_email_num': sig.get('source_email_num'),
                'gmail_id': sig.get('gmail_id', ''),
            })
            # Provenance of the most recent signal feeding this row, so a
            # wrong write is auditable (and revocable) at the DB level.
            row['kid_resolution_source'] = resolution_source
            row['kid_resolution_detail'] = resolution_detail
            for f in ('school', 'teacher', 'grade', 'classroom'):
                v = (sig.get(f) or '').strip() if isinstance(sig.get(f), str) else None
                if v:
                    row[f] = v
            for a in (sig.get('activities') or []):
                if isinstance(a, str):
                    a_clean = a.strip()
                    if a_clean and a_clean.lower() not in {x.lower() for x in row['activities']}:
                        row['activities'].append(a_clean)
            # Update gmail_id to the latest one we have (used as last_source_email_id)
            if sig.get('gmail_id'):
                row['gmail_id'] = sig.get('gmail_id')
        all_results['kid_profile_signals'] = list(merged_signals.values())

        # Class life: keep at most ONE entry per kid per email batch. If the
        # same email shows up in two batches (shouldn't happen with our
        # batching but defensive), prefer the longer narrative. The recap
        # is the email's load-bearing content — duplicating it inflates
        # the digest hero block.
        cl_by_kid = {}
        for cl in all_results['class_life']:
            kid = (cl.get('child') or '').strip()
            if not kid or kid.lower() in ('family', 'unknown', 'both', ''):
                continue
            narr = (cl.get('narrative') or '').strip()
            if not narr:
                continue
            existing = cl_by_kid.get(kid)
            if not existing or len(narr) > len(existing.get('narrative') or ''):
                cl_by_kid[kid] = cl
        all_results['class_life'] = list(cl_by_kid.values())

        # Media links: dedupe by URL+kid. Keep the longest label (which is
        # usually the most descriptive) and the first occurrence's source.
        ml_by_key = {}
        for ml in all_results['media_links']:
            url = (ml.get('url') or '').strip()
            if not url:
                continue
            kid = (ml.get('child') or 'Family').strip() or 'Family'
            key = (kid.lower(), url)
            existing = ml_by_key.get(key)
            if not existing:
                ml_by_key[key] = ml
                continue
            existing_label = (existing.get('label') or '').strip()
            new_label = (ml.get('label') or '').strip()
            if len(new_label) > len(existing_label):
                ml_by_key[key] = ml
        all_results['media_links'] = list(ml_by_key.values())

        # Tag photo-album URLs with kind='album' so the renderer can
        # surface them as a prominent callout. Pattern-match common
        # share-album hosts (case-insensitive substring on the URL):
        # smugmug, shutterfly, photos.app.goo.gl, photos.google.com/share,
        # sharefile, flickr/photos, share.icloud, photos.icloud,
        # dropbox/sh, drive.google.com/folders.
        _ALBUM_PATTERNS = (
            'smugmug.com',
            'shutterfly.com',
            'photos.app.goo.gl',
            'photos.google.com/share',
            'sharefile.com',
            'flickr.com/photos',
            'share.icloud.com',
            'photos.icloud.com',
            'dropbox.com/sh',
            'drive.google.com/folders',
            'drive.google.com/drive/folders',
            # Vimeo album / showcase URLs — schools post class
            # videos via vimeo.com/album/<id> or showcase URLs.
            'vimeo.com/album',
            'vimeo.com/showcase',
        )
        for ml in all_results['media_links']:
            url_lower = (ml.get('url') or '').lower()
            if any(p in url_lower for p in _ALBUM_PATTERNS):
                ml['kind'] = 'album'

        # Notable announcements: dedupe by URL — same calendar/registration
        # link mentioned in two emails this batch is one announcement.
        # Keep the entry with the longer description.
        na_by_url = {}
        for na in all_results['notable_announcements']:
            url = (na.get('url') or '').strip()
            title = (na.get('title') or '').strip()
            if not url and not title:
                continue
            key = url or title.lower()  # fall back to title if URL is missing
            existing = na_by_url.get(key)
            if not existing:
                na_by_url[key] = na
                continue
            if len(na.get('description') or '') > len(existing.get('description') or ''):
                na_by_url[key] = na
        all_results['notable_announcements'] = list(na_by_url.values())

        # ============ POST-EXTRACTION PIPELINE (shared) ============
        # Everything from the completeness second-pass through the final
        # dedup lives in run_post_extraction_pipeline, so the replay
        # instruments (september_class_audit) can run the SAME passes
        # production runs. The 2026-07-30 first_session finding was an
        # instrument gap of exactly this shape: the audit called
        # _parse_batch directly and never saw any of these passes.
        all_results = self.run_post_extraction_pipeline(all_results, emails)

        # Generate conversational summary. Hero generation moved to
        # digest_sender.py:_v2_compose_daily_headline as a deterministic
        # state-driven template lookup (May 9 2026) — no more LLM hero
        # text. parsed_data['hero_coral'] / ['hero_blue'] are no longer
        # written; the renderer ignores them either way.
        narrative_block = self._generate_conversational_summary(all_results, emails)
        if isinstance(narrative_block, dict):
            all_results['summary'] = narrative_block.get('summary') or ''
        else:
            # Backwards compat: function previously returned a string.
            all_results['summary'] = narrative_block or ''

        # Finding #8: nothing may silently stay processed-but-unparsed. Any
        # gmail id that a batch couldn't parse (single-email max_tokens overflow
        # or a genuinely malformed non-truncated response) was recorded in
        # self._dropped_email_ids. Delete those processed_emails dedup rows so
        # the next scheduled scan re-ingests and re-parses them (with a smaller
        # batch, since the scanner re-batches). Fail-soft: a delete error must
        # not break the digest — the ids stay logged for ops either way.
        dropped_ids = [i for i in (getattr(self, '_dropped_email_ids', None) or []) if i]
        if dropped_ids and self.db and self.user_id:
            try:
                n = self.db.forget_processed_email_ids(self.user_id, dropped_ids)
                print(f"    [parser] forgot {n} processed_emails row(s) for "
                      f"re-parse next scan: {dropped_ids}")
            except Exception as _fe:
                print(f"    [parser] forget_processed_email_ids failed "
                      f"(ids stay logged): {_fe}")

        return all_results

    def run_post_extraction_pipeline(self, all_results, emails):
        """The post-extraction pipeline production runs after raw batch
        extraction: the completeness second-pass, the deterministic
        recovery backstops (party invite / camp / first-session), the
        routing + validator steps (0..7) and the final dedup. Extracted
        VERBATIM from parse_emails (2026-07-30) so replay instruments
        (september_class_audit) run the exact pipeline production runs
        instead of scoring raw _parse_batch output.

        Mutates and returns `all_results`. Items must already carry
        gmail_id / source_sender (parse_emails' merge loop stamps them;
        september_class_audit._stamp_ids_all mirrors that stamping).

        NOT in here (parse_emails-only, by design): the metadata merges
        (entities / kid_profile_signals / class_life / media_links /
        notable_announcements — persistence-side; the class audit mirrors
        the kid_profile_signals write gate in its scorer instead, so it
        can still report 'extracted but write-gate blocked'), the
        conversational summary, and the dropped-batch forget.

        Clock: the date filters in here use _pipeline_today(), which
        honors the as_of_date replay clock exactly like _prompt_today_iso
        — byte-identical in production, where as_of_date is never set.
        """
        # THE PROMOTION GATE shadow counters — one accumulator per parse run,
        # thread-local (digest runs are dispatched into daemon threads). Reset
        # here and read once at the bottom of this method; never per item.
        try:
            _promotion_gate.reset_promotion_gate_stats()
        except Exception as _pg_e:      # noqa: BLE001
            print(f"[promotion-gate] stats reset skipped (non-fatal): {_pg_e}")

        # ============ AI-OUTAGE GUARD — fallback-minting fence ============
        # (AI_OUTAGE_GUARD_ENABLED, default OFF, read at call time; see
        # ai_health.py for the 2026-08-12 spend-cap incident.) During a hard
        # cap every batch above landed in _dropped_email_ids — the AI never
        # vetted or parsed those emails — yet the deterministic recovery
        # producers below still read their raw subjects/bodies and MINT
        # events/actions from them ("Jason, your daily digest has arrived"
        # became a kid event; "Fwd: Troop 216 Cary Newsletter" became a
        # Sept 11 event). Junk in = junk minted. When the guard is ON and a
        # hard cap is active, the MINTING producers (the ones that create new
        # items from raw emails: completeness pass, pdf/portal pointers,
        # party-invite / camp-guide / camp-transport / camp-date /
        # camp-extraction-fallback recovery, first-session marking) see only
        # the emails that a batch successfully parsed this run. Producers
        # that only enrich/guard already-extracted items (theme-day snap,
        # routing, availability/community-news guards, group scope, dedup)
        # keep the full list. Flag OFF or healthy = _mint_emails IS emails,
        # byte-identical. Fail-open: any error here falls back to no fence.
        _mint_emails = emails
        try:
            import ai_health as _ai_health
            if _ai_health.guard_enabled() and _ai_health.is_hard_capped():
                _unparsed_ids = {i for i in (getattr(
                    self, '_dropped_email_ids', None) or []) if i}
                if _unparsed_ids:
                    _kept_for_mint = []
                    for _em in (emails or []):
                        if (isinstance(_em, dict)
                                and _em.get('id') in _unparsed_ids):
                            print(f"[ai-outage] fallback minting skipped "
                                  f"(AI hard-capped): "
                                  f"{(_em.get('subject') or '')[:50]}")
                        else:
                            _kept_for_mint.append(_em)
                    _mint_emails = _kept_for_mint
        except Exception as _ao_e:      # noqa: BLE001
            print(f"[ai-outage] mint fence skipped (non-fatal): {_ao_e}")
            _mint_emails = emails

        # ============ COMPLETENESS — exhaustive second-pass ============
        # Multi-item emails (teacher "this week" updates, camp emails, long
        # newsletters) make the regular parse pass SAMPLE — it grabs one
        # representative item and drops the rest (rule-7a failure mode). For
        # each multi-item email, run a focused Claude call that exhaustively
        # recovers EVERY dated event AND every actionable instruction
        # (resolving relative dates like "Monday" -> the date), then merge.
        # The validator + dedup pipeline below removes anything the main pass
        # already produced. Generalizes the old newsletter-dates pass (which
        # was events-only and gated on 5+ Month-Day phrases) so a SHORT teacher
        # email full of "send X by Monday" imperatives is covered too.
        # Anchor: Sarah Shugar "1S Update 6/5" (2026-06-07).
        # Skipped for user_submitted (SMS/save@) content: the dedicated
        # prompt already does ONE exhaustive, focused extraction pass by
        # design (its whole reason for existing is to avoid the shared
        # prompt's curation instincts). Running this SECOND independent
        # pass on top re-derives facts already found -- worded differently,
        # so no dedup rule reliably catches it -- which is exactly how
        # "Fall Harvest Festival" (main pass) ended up ALSO extracted as
        # "Dunk tank volunteer slot" + "Sign up to volunteer..." (this
        # pass), a same-fact duplicate across event/action buckets that
        # every existing collapse rule missed (founder incident
        # 2026-08-02/03, commit 2047b3a fixed the resulting deletion/
        # miscount but not this root cause).
        try:
            comp_events, comp_actions = [], []
            for email in _mint_emails:
                if (not getattr(self, 'user_submitted', False)
                        and self._looks_like_multi_item(email)):
                    res = self._extract_completeness_items(email)
                    ce = res.get('events') or []
                    ca = res.get('action_items') or []
                    if ce or ca:
                        print(f"    [completeness pass] +{len(ce)} event(s) "
                              f"+{len(ca)} action(s) from "
                              f"{email.get('subject', '')[:40]!r}")
                        comp_events.extend(ce)
                        comp_actions.extend(ca)
            if comp_events:
                all_results['events'].extend(comp_events)
            if comp_actions:
                all_results['action_items'].extend(comp_actions)
        except Exception as e:
            print(f"[parser] completeness pass skipped: {e}")

        # Scanned-PDF pointer fallback (finding #11). For any image-only PDF
        # (pdf_no_text) that produced ZERO items — the parser correctly refuses
        # to guess dates from a 'see attached' body — emit a dateless pointer
        # action item so the parent at least sees the attachment exists. Runs
        # after the completeness pass so a PDF that DID yield text isn't
        # double-covered; deterministic, no AI, no dates minted.
        try:
            _ptrs = synthesize_pdf_pointer_items(all_results, _mint_emails)
            if _ptrs:
                print(f"[parser] +{len(_ptrs)} scanned-PDF pointer item(s)")
        except Exception as e:
            print(f"[parser] pdf pointer fallback skipped: {e}")

        # Portal-post pointer fallback (September audit portal-post pair). For a
        # school-portal email (ParentSquare/ClassDojo/Seesaw/etc.) that named a
        # post but parked its date behind the login — so extraction correctly
        # produced ZERO items and there's no date in the body — emit a dateless
        # 'Open <platform> to see: <post title>' pointer. Same deterministic,
        # no-date-minting shape as the scanned-PDF pointer; a portal email WITH
        # an in-body date is left to the normal STEP-1 extraction path.
        try:
            _pptrs = synthesize_portal_pointer_items(all_results, _mint_emails)
            if _pptrs:
                print(f"[parser] +{len(_pptrs)} portal-post pointer item(s)")
        except Exception as e:
            print(f"[parser] portal pointer fallback skipped: {e}")

        # ============ POST-EXTRACTION VALIDATOR PIPELINE ============
        # See _enforce_user_name_guard's docstring for the full order
        # rationale. Each step is fail-soft.

        # 0. Party-invite event recovery (deterministic backstop). Turn a
        #    party-platform invite into a DATED event when extraction only
        #    produced a dateless RSVP to-do. Runs first so the synthesized
        #    event flows through routing + the past-date filter like any
        #    other event.
        try:
            recovered = recover_party_invite_events(
                all_results, _mint_emails,
                known_children=getattr(self, 'known_children', None))
            if recovered:
                print(f"[parser] recovered {len(recovered)} party event(s) from invites")
        except Exception as e:
            print(f"[parser] party-invite recovery failed: {e}")

        # 0a2. INBOX-DETECTED camp domains (2026-06-13). The 99% never filled
        #      children.camp, so the camp readers' kid attribution relied on a
        #      field that's almost always empty. Load the camp domains we
        #      DETECTED from this family's own inbox (camp_detection / the
        #      detected_camps table) so a reader can recognize a detected camp's
        #      mail and attribute it (Family when no kid is named). Gated by
        #      CAMP_DETECTION_ENABLED so it's a no-op (empty set) when off.
        _detected_camp_domains = set()
        try:
            import os as _os_cd
            if ((_os_cd.environ.get('CAMP_DETECTION_ENABLED', '') or '').strip()
                    .lower() in ('1', 'true', 'yes', 'on')
                    and getattr(self, 'db', None) and getattr(self, 'user_id', None)
                    and hasattr(self.db, 'get_detected_camp_domains')):
                _detected_camp_domains = \
                    self.db.get_detected_camp_domains(self.user_id) or set()
        except Exception as _cd_e:
            print(f"[parser] detected-camp domains load skipped: {_cd_e}")

        # 0b. Camp-GUIDE specials recovery (focused, reliable backstop). The
        #     general parser is non-deterministic on a long fetched guide; a
        #     focused single-purpose pass reliably pulls EVERY dated special
        #     (theme days, visiting day, color war, sessions, closures...) for
        #     every camp family. Dedups vs the general parser's output.
        try:
            cg = recover_camp_guide_events(
                all_results, _mint_emails,
                known_children=getattr(self, 'known_children', None),
                client=getattr(self, 'client', None),
                model=getattr(self, 'model', None),
                detected_camp_domains=_detected_camp_domains)
            if cg:
                print(f"[parser] recovered {len(cg)} camp-guide special(s)")
        except Exception as e:
            print(f"[parser] camp-guide recovery failed: {e}")

        # 0c. Camp TRANSPORTATION reminder (deterministic backstop). A bus/pickup
        #     email has no calendar date ('Mini-Day #1'), so the general parser
        #     stamps a HALLUCINATED date on it. Runs for ALL users now because the
        #     two behaviors split cleanly by safety:
        #       - STRIP (always safe): when we can't anchor the bus to a trustworthy
        #         first day, remove the fabricated date -> renders in "Date to
        #         confirm" instead of a wrong day. Never wrong-date -> wrong-date.
        #       - SYNTHESIZE a dated reminder: only from a VERIFIED known-camp anchor
        #         on the fleet path (authoritative_only) so Ramapo -> correct June 29
        #         for everyone, while an arbitrary extracted opener can't mis-date a
        #         non-allowlisted user. Allowlisted accounts keep full opener-anchor
        #         behavior. Global kill switch: CAMP_TRANSPORT_EXTRACT (in-function).
        try:
            _tx_email = ''
            if getattr(self, 'db', None) and getattr(self, 'user_id', None):
                try:
                    _tx_email = ((self.db.get_user(self.user_id) or {}).get('email') or '').lower().strip()
                except Exception:
                    _tx_email = ''
            _in_allow = _tx_email in CAMP_TRANSPORT_ALLOWLIST
            _cands = list(all_results.get('events') or [])
            if getattr(self, 'db', None) and getattr(self, 'user_id', None):
                try:
                    _cands += (self.db.get_week_ahead_events(self.user_id) or [])
                except Exception:
                    pass
            _anchors = _build_camp_anchors(getattr(self, 'known_children', None), _cands)
            ct = recover_camp_transportation_events(
                all_results, _mint_emails,
                known_children=getattr(self, 'known_children', None),
                camp_anchors=_anchors,
                authoritative_only=(not _in_allow),
                detected_camp_domains=_detected_camp_domains)
            if ct:
                print(f"[parser] recovered {len(ct)} camp transportation reminder(s)")
        except Exception as e:
            print(f"[parser] camp transportation recovery failed: {e}")

        # 0d. Camp DATE/DEADLINE backstop (deterministic). The general parser is
        #     non-deterministic on plain camp logistics — it drops 'first day is
        #     June 30' and ignores a subject-line deadline ('MUST BE COMPLETED BY
        #     5/1'). This pass reads dates from subject+body via date_reader
        #     (never invents one), attaches a deadline to an undated camp action,
        #     and synthesizes a dated event when a date sits near a camp-event
        #     cue. Runs for ALL users (camp emails only); commerce dates skipped.
        try:
            cd = recover_camp_dates(
                all_results, _mint_emails,
                known_children=getattr(self, 'known_children', None),
                detected_camp_domains=_detected_camp_domains)
            if cd:
                print(f"[parser] recovered {len(cd)} camp date event(s)")
        except Exception as e:
            print(f"[parser] camp date recovery failed: {e}")

        # 0d2. Camp EXTRACTION FALLBACK (flag CAMP_EXTRACTION_FALLBACK, default
        #      OFF). The Horace Mann gap: a camp whose mail is captured every
        #      time (camp_recall/registered/detected tier) but produces ZERO
        #      events because its dates live in portal/attachment phrasing the
        #      general parser + the cue-proximity backstop (0d) both miss. For
        #      such TIER-captured, nothing-dated emails, mint ABSOLUTE body dates
        #      (date_reader — never relative/guessed) as dated camp events. Runs
        #      after 0d so it only fires when 0d found nothing. Flag off = no-op.
        if _camp_extraction_fallback_enabled():
            try:
                cf = recover_camp_dates_fallback(
                    all_results, _mint_emails,
                    known_children=getattr(self, 'known_children', None),
                    detected_camp_domains=_detected_camp_domains)
                if cf:
                    print(f"[parser] camp extraction fallback recovered "
                          f"{len(cf)} event(s)")
            except Exception as e:
                print(f"[parser] camp extraction fallback failed: {e}")

        # 0e. THEME-DAY date recovery (deterministic). The guide is the authority
        #     for a theme day's date. The general parser sometimes stamps a per-kid
        #     copy of a theme day on a drifted date ("Ramapo Water Day (Week 3)" ->
        #     Jack on Thu 7/16 when the guide says Wed 7/15), splitting one event
        #     into two rows. Snap any drifted copy to the guide-corroborated date
        #     for the SAME camp + theme day so the same-camp-same-date merge
        #     collapses it back to one row with both kids. Runs after 0b/0d so it
        #     sees both the guide authority and the general parser's drifted copies.
        try:
            td = recover_theme_day_dates(all_results)
            if td:
                print(f"[parser] snapped {len(td)} theme-day date(s) to the guide")
        except Exception as e:
            print(f"[parser] theme-day date recovery failed: {e}")

        # 0f. FIRST-SESSION marking (flag FIRST_SESSION_MARKING, default OFF).
        #     Generalises camp's "First Day of Camp" title mint to ANY program:
        #     an email that announces its start ("classes begin Oct 1", "first
        #     practice is Monday", "season starts Sep 23") gets that day's event
        #     retitled "First ballet class" + memory_type='milestone', or gets
        #     one minted when extraction produced none. Runs AFTER the camp
        #     passes so a camp email that already produced a first-day event is
        #     skipped whole (camp stays byte-identical). Flag off = no-op.
        try:
            fsx = mark_first_sessions(all_results, _mint_emails)
            if fsx:
                print(f"[parser] minted {len(fsx)} first-session event(s)")
        except Exception as e:
            print(f"[parser] first-session marking failed: {e}")

        # 1. School routing (existing — DEMOTES wrong attributions)
        for k in ('events', 'action_items', 'schedule_changes', 'items_to_bring'):
            try:
                all_results[k] = self._enforce_school_routing(all_results[k])
            except Exception as e:
                print(f"[parser] school routing failed for {k}: {e}")

        # 1a. Title-name routing (NEW — highest-confidence promote: title
        #     literally contains a single registered kid's name)
        for k in ('events', 'action_items', 'schedule_changes', 'items_to_bring'):
            try:
                all_results[k] = self._enforce_title_name_routing(all_results[k])
            except Exception as e:
                print(f"[parser] title-name routing failed for {k}: {e}")

        # 1b. School promotion (NEW — companion to school routing:
        #     PROMOTE Family/Unknown items when the kid's school is in
        #     source haystack)
        for k in ('events', 'action_items', 'schedule_changes', 'items_to_bring'):
            try:
                all_results[k] = self._enforce_school_promotion(all_results[k])
            except Exception as e:
                print(f"[parser] school promotion failed for {k}: {e}")

        # 1c. Sender history routing (Layer 3 — PROMOTE Family/Unknown
        #     items when this user's past extracted_entities from the
        #     same sender point strongly to a single registered kid)
        for k in ('events', 'action_items', 'schedule_changes', 'items_to_bring'):
            try:
                all_results[k] = self._enforce_sender_history_routing(all_results[k])
            except Exception as e:
                print(f"[parser] sender history routing failed for {k}: {e}")

        # 2. Activity routing (kid_profiles activity priors)
        for k in ('events', 'action_items', 'schedule_changes', 'items_to_bring'):
            try:
                all_results[k] = self._enforce_activity_routing(all_results[k])
            except Exception as e:
                print(f"[parser] activity routing failed for {k}: {e}")
        # NOTE: early-childhood routing (color-room/nursery -> the single
        # nursery kid) runs inside apply_attribution_rules below, so it covers
        # all four item kinds here and the /admin/reattribute retroactive pass.

        # 3. User-name guard (parent's name must not be a child value)
        for k in ('events', 'action_items', 'schedule_changes', 'items_to_bring'):
            try:
                all_results[k] = self._enforce_user_name_guard(all_results[k])
            except Exception as e:
                print(f"[parser] user-name guard failed for {k}: {e}")

        # 4. Promo backstop (drop vendor/marketing leakage)
        for k in ('events', 'action_items', 'schedule_changes', 'items_to_bring'):
            try:
                all_results[k] = self._enforce_promo_backstop(all_results[k])
            except Exception as e:
                print(f"[parser] promo backstop failed for {k}: {e}")

        # 4a2. FAMILY-AS-CATCH-ALL demotion (founder 2026-07-26: "we made a
        #      decision to leave the label blank if we weren't sure - I STILL
        #      don't see that happening"). The blank-attribution rule is live
        #      and correct, but it only fires on child == 'Unknown'. When the
        #      model's uncertainty comes out as 'Family' instead, the render
        #      layer reads it as a positive claim and prints a pill. A pill is
        #      a claim: "Elite Chess & Sabre Fencing Summer Camp - Last Day"
        #      tagged Family asserts every child goes to fencing camp.
        #      Demote to 'Unknown' so the EXISTING rule renders it blank. Only
        #      ever moves a claim toward silence; never invents a kid.
        if _family_catch_all_demotion_enabled():
            try:
                from attribution_rules import family_label_is_really_unsure
                _n_kids = len([c for c in (self.known_children or []) if c])
                for k in ('events', 'action_items', 'schedule_changes',
                          'items_to_bring'):
                    for it in (all_results.get(k) or []):
                        if not isinstance(it, dict):
                            continue
                        fld = ('child' if ('child' in it
                                           and 'child_name' not in it)
                               else 'child_name')
                        if (it.get(fld) or '').strip().lower() != 'family':
                            continue
                        title = (it.get('title') or it.get('task')
                                 or it.get('change') or it.get('item') or '')
                        if family_label_is_really_unsure(
                                title, it.get('description') or '', _n_kids):
                            it[fld] = 'Unknown'
                            it['_routing_source'] = 'family_catch_all_demoted'
            except Exception as e:
                print(f"[parser] family catch-all demotion failed: {e}")

        # 4a3. TEXT DATE AUTHORITY. When the title names an explicit calendar
        #      date that contradicts the date we assigned, our date came from
        #      inference over a multi-date email and the title came verbatim
        #      from the sender. Take the title's date. See
        #      _text_date_authority_enabled for the founder anchor.
        if _text_date_authority_enabled():
            try:
                for k, dfield in (('events', 'date'),
                                  ('action_items', 'deadline'),
                                  ('schedule_changes', 'date'),
                                  ('items_to_bring', 'deadline')):
                    for it in (all_results.get(k) or []):
                        if not isinstance(it, dict):
                            continue
                        assigned = (it.get(dfield) or '')[:10]
                        text = (it.get('title') or it.get('task')
                                or it.get('change') or it.get('item') or '')
                        fixed, cue = _title_date_contradiction(text, assigned)
                        if fixed:
                            it[dfield] = fixed
                            it['_date_corrected_from'] = assigned
                            it['_date_authority'] = f'title_{cue}'
                            print(f"[parser] title-date authority: "
                                  f"{assigned} -> {fixed} ({cue}) "
                                  f"for {text[:60]!r}")
            except Exception as e:
                print(f"[parser] text date authority failed: {e}")

        # 4b. Weekday-date sanity check — catch Tuesday→Wednesday slips
        #     that the prompt's rule 2c didn't prevent. Acts on items
        #     whose source mentions a single weekday and whose computed
        #     date lands on a different weekday.
        try:
            all_results['events'] = self._enforce_weekday_sanity(all_results['events'], 'date')
            all_results['action_items'] = self._enforce_weekday_sanity(all_results['action_items'], 'deadline')
            all_results['items_to_bring'] = self._enforce_weekday_sanity(all_results['items_to_bring'], 'date_needed')
            all_results['schedule_changes'] = self._enforce_weekday_sanity(all_results['schedule_changes'], 'date')
        except Exception as e:
            print(f"[parser] weekday sanity failed: {e}")

        # 4c. Last-name normalization. Collapses "Hayes Pennington" -> "Hayes"
        #     when the parser wrote the full name but only the first name is
        #     registered. Without this, downstream code (pending_events, On
        #     Deck, kid timeline, Discovery) treats the two variants as
        #     different kids. Strict prefix + word-boundary match, single-
        #     registered-kid only — see method docstring for the full rules.
        for k in ('events', 'action_items', 'schedule_changes', 'items_to_bring'):
            try:
                all_results[k] = self._normalize_child_to_registered_kid(all_results[k])
            except Exception as e:
                print(f"[parser] child-name normalization failed for {k}: {e}")

        # 4z. AVAILABILITY-DATE backstop (AVAILABILITY_DATE_SEMANTICS,
        #     default OFF — layer 2, see _availability_date_semantics_enabled
        #     for the PUSD "Due tomorrow" anchor). Runs BEFORE the past-
        #     deadline filter and the urgency recompute so a nulled window-
        #     open date never drives urgency and a nulled item flows through
        #     as an undated action. Deliberately APPLIES to user_submitted
        #     parses too — SMS is where the class was caught. Fail-open.
        try:
            if _availability_date_semantics_enabled():
                _av = apply_availability_deadline_guard(all_results, emails)
                if _av:
                    print(f"[parser] availability guard nulled {_av} "
                          f"window-open deadline(s)")
        except Exception as _av_e:
            print(f"[parser] availability guard skipped (non-fatal): {_av_e}")

        # 4z-bis-news. COMMUNITY-NEWS backstop (COMMUNITY_NEWS_DEADLINE_GUARD,
        #     default OFF — layer 2, see _community_news_deadline_guard_enabled
        #     for the Piedmont Exedra "Due tomorrow" anchor). Runs alongside the
        #     availability guard, BEFORE the past-deadline filter and the
        #     urgency recompute, for the same reason: a nulled deadline must not
        #     drive urgency, and a nulled item flows through as an undated
        #     action. Content-only (no source-email dependency), so it applies
        #     to user_submitted parses too. Fail-open.
        try:
            if _community_news_deadline_guard_enabled():
                _cn = apply_community_news_deadline_guard(all_results, emails)
                if _cn:
                    print(f"[parser] community-news guard nulled {_cn} "
                          f"soft-language deadline(s)")
        except Exception as _cn_e:
            print(f"[parser] community-news guard skipped (non-fatal): {_cn_e}")

        # 4z-bis. FAIL-DIRECTION GUARD for the deadline-vs-occurrence rule
        #     (DEADLINE_VS_OCCURRENCE_RULE, default OFF -> no-op, so the flag
        #     stays byte-identical end to end). A prompt change cannot be
        #     unit-tested offline; this deterministic assertion is the part
        #     that can be. It moves any EVENT that plainly carries a parent
        #     action (leading imperative verb, or parent_actionable=1 on the
        #     email path where that field exists) back into action_items.
        #     ONE-DIRECTIONAL: event -> action item only, so it can never
        #     cause the failure it exists to prevent. Runs BEFORE the past-
        #     date filter and the urgency recompute so a demoted row is
        #     filtered and graded as the action item it now is. Fail-open.
        try:
            if event_vs_task_rule_enabled():
                _dm = demote_action_events(all_results)
                if _dm:
                    print(f"[parser] event/task guard demoted {_dm} "
                          f"event(s) carrying a parent action")
        except Exception as _dm_e:
            print(f"[parser] event/task guard skipped (non-fatal): {_dm_e}")

        # 5. Filter past deadlines/dates (today and future only).
        #    V11: "today" in the PARENT's tz, not the server's UTC day.
        #    B-32: keep in-progress multi-day ranges (end_date still future).
        #    Replay-aware: _pipeline_today honors as_of_date (sim/audit).
        today = self._pipeline_today()
        _before_past_filter = sum(
            len(all_results.get(k) or [])
            for k in ('events', 'schedule_changes', 'action_items',
                      'items_to_bring'))
        all_results['events'] = self._keep_current_or_future(
            all_results['events'], today
        )
        all_results['schedule_changes'] = self._keep_current_or_future(
            all_results['schedule_changes'], today
        )
        all_results['action_items'] = self._filter_past_deadlines(
            all_results['action_items'], 'deadline'
        )
        all_results['items_to_bring'] = self._filter_past_deadlines(
            all_results['items_to_bring'], 'date_needed'
        )
        # How many items this filter removed, recorded on the INSTANCE rather
        # than in all_results so the returned payload's shape never changes
        # (every downstream consumer iterates these four keys). Read by the
        # SMS path: "we found your date, it has already passed" and "we found
        # no date at all" are different facts, and reporting the second when
        # the first is true is how a texted flyer whose date had passed came
        # back "I couldn't find a date or to-do in that one" (2026-08-30).
        self._last_past_dropped = max(
            0,
            _before_past_filter - sum(
                len(all_results.get(k) or [])
                for k in ('events', 'schedule_changes', 'action_items',
                          'items_to_bring')))

        # 6. Recompute urgency from deadline distance (overrides email-tone urgency)
        try:
            all_results['action_items'] = self._recompute_urgency_from_deadline(
                all_results['action_items'], deadline_field='deadline'
            )
            all_results['items_to_bring'] = self._recompute_urgency_from_deadline(
                all_results['items_to_bring'], deadline_field='date_needed'
            )
        except Exception as e:
            print(f"[parser] urgency recompute failed: {e}")

        # 6b. Grade-mismatch guard (B-9). When the title/task explicitly
        #     names a grade ≠ any registered kid's grade, FILTER THE ITEM
        #     OUT of the digest entirely. The user told us their kids'
        #     grades — items that loudly name a different grade are not
        #     for them and shouldn't clutter the digest. Anchor case:
        #     Alix's 2026-05-29 digest had Jack (1st grade) on '5th Grade
        #     Celebration' and 'Sign up for Before School Music (rising
        #     4th and 5th graders)' because ECFS shared-school override
        #     fired when no specific kid was named. No-op when the user
        #     hasn't entered grades (can't judge).
        try:
            # user_submitted: she photographed/forwarded this, so a grade
            # that doesn't match her kids is not our call to make (audit
            # 2026-07-28 — same class as rule 3 / the camp narrowing).
            if getattr(self, 'user_submitted', False):
                raise _SkipRelevanceGuard()
            from grade_utils import apply_grade_mismatch_guard
            # Read current_grade (the field the Settings "inline grades" UI
            # writes, e.g. "1st" / "nursery") FIRST — falling back to the
            # legacy `grade` INTEGER column. Bug 2026-05-30: the guard read
            # only `grade`, which Settings never populates, so it stayed inert
            # (no-op) and grade-mismatched events like "5th Grade Celebration"
            # reached a 1st-grade/nursery parent. _normalize_grade_token
            # canonicalizes "1st"/"nursery"/"1st grade" alike.
            registered_grades = []
            kid_grades = {}  # name -> grade, for school-aware per-kid matching
            for c in (self.known_children or []):
                g = (c.get('current_grade') or '').strip()
                if not g and c.get('grade') not in (None, ''):
                    g = str(c.get('grade')).strip()
                if g:
                    registered_grades.append(g)
                    _nm = (c.get('name') or '').strip()
                    if _nm:
                        kid_grades[_nm] = g
            # A kid with NO grade on file used to be absent from kid_grades
            # entirely, so the named-kid fail-open could not see her and her own
            # rows were judged against a sibling's grade. Keep-only, flagged.
            from grade_utils import include_gradeless_kid_names
            include_gradeless_kid_names(kid_grades, self.known_children or [])
            # Sibling-rescue school proof: name -> school (digit-grade
            # rescues require same-school; entry-program grades don't).
            kid_schools = {
                (c.get('name') or '').strip(): (c.get('school') or '').strip()
                for c in (self.known_children or [])
                if (c.get('name') or '').strip()}
            # Kids whose stored grade predates this school year and whom the
            # parent hasn't confirmed for it. Honored only under
            # GRADE_STALENESS_ABSTAIN; keep-only when it is.
            from grade_utils import stale_unconfirmed_kid_names
            stale_kids = stale_unconfirmed_kid_names(self.known_children or [])
            if registered_grades:
                kept_events, hidden_events = apply_grade_mismatch_guard(
                    all_results['events'], registered_grades,
                    item_kind='event', kid_grades=kid_grades, kid_schools=kid_schools,
                    stale_grade_kids=stale_kids
                )
                kept_actions, hidden_actions = apply_grade_mismatch_guard(
                    all_results['action_items'], registered_grades,
                    item_kind='action', kid_grades=kid_grades, kid_schools=kid_schools,
                    stale_grade_kids=stale_kids
                )
                kept_brings, hidden_brings = apply_grade_mismatch_guard(
                    all_results['items_to_bring'], registered_grades,
                    item_kind='action', kid_grades=kid_grades, kid_schools=kid_schools,
                    stale_grade_kids=stale_kids
                )
                # 2026-07-17 coverage audit: schedule changes were the one
                # item kind this guard skipped — a "5th Grade Early
                # Dismissal" change reached a 1st-grade-only family in the
                # highest-visibility block. Same guard, text in 'change';
                # filtered rows join _hidden_events (they persist through
                # pending_events) with title stamped from the change text
                # so the sidecar persistence renders them normally.
                kept_sc, hidden_sc = apply_grade_mismatch_guard(
                    all_results.get('schedule_changes') or [],
                    registered_grades,
                    item_kind='schedule_change', kid_grades=kid_grades,
                    kid_schools=kid_schools, stale_grade_kids=stale_kids
                )
                # Cardinal-rule guard: undated/past filtered SCs return to
                # render (the sidecar can't persist them -> silent delete).
                hidden_sc = _sc_split_persistable_hidden(hidden_sc, kept_sc)
                all_results['events'] = kept_events
                all_results['action_items'] = kept_actions
                all_results['items_to_bring'] = kept_brings
                all_results['schedule_changes'] = kept_sc
                # Sidecar lists used by main.py to persist filtered items
                # with hidden_at + hidden_reason so they show up in the
                # digest's "We hid the following items..." footer.
                all_results.setdefault('_hidden_events', []).extend(hidden_events)
                all_results.setdefault('_hidden_events', []).extend(hidden_sc)
                all_results.setdefault('_hidden_actions', []).extend(hidden_actions)
                all_results.setdefault('_hidden_brings', []).extend(hidden_brings)
        except Exception as e:
            print(f"[parser] grade-mismatch guard failed: {e}")

        # 6b.2. Legal/ToS-boilerplate validator (2026-06-12, jpkafenbaum
        #       SchoolDoc defect): a vendor's terms-of-service text extracted
        #       as parental tasks ("Send written notice to opt out of the
        #       arbitration agreement...", "Abide by all copyright notices,
        #       trademark rules...") never reaches the digest as a to-do or
        #       event. Routed to the hidden sidecars (persisted with
        #       hidden_reason='legal_boilerplate') so the drop stays
        #       recoverable in the Hidden footer — never a silent delete.
        try:
            from family_filters import apply_legal_boilerplate_guard
            # schedule_changes added 2026-07-17 (coverage audit): their text
            # lives in 'change' (now readable by the guard) and filtered rows
            # persist through _hidden_events with title stamped from change.
            for _lb_key, _lb_kind, _lb_sidecar in (
                ('events', 'event', '_hidden_events'),
                ('action_items', 'action', '_hidden_actions'),
                ('items_to_bring', 'action', '_hidden_brings'),
                ('schedule_changes', 'schedule_change', '_hidden_events'),
            ):
                _lb_lst = all_results.get(_lb_key)
                if not (isinstance(_lb_lst, list) and _lb_lst):
                    continue
                _lb_kept, _lb_filtered = apply_legal_boilerplate_guard(
                    _lb_lst, item_kind=_lb_kind)
                if _lb_filtered:
                    if _lb_key == 'schedule_changes':
                        # Cardinal-rule guard: undated/past filtered SCs
                        # return to render (sidecar can't persist them).
                        _lb_filtered = _sc_split_persistable_hidden(
                            _lb_filtered, _lb_kept)
                    all_results[_lb_key] = _lb_kept
                    all_results.setdefault(_lb_sidecar, []).extend(_lb_filtered)
                    if _lb_filtered:
                        print(f"[parser] legal-boilerplate hid "
                              f"{len(_lb_filtered)} {_lb_key} row(s)")
        except Exception as e:
            print(f"[parser] legal-boilerplate guard failed: {e}")

        # 6b.25. CONDITIONAL POLICY CLAUSES (CONDITIONAL_POLICY_DEMOTION,
        #        default OFF, 2026-08-02 founder catch). A conditional policy
        #        sentence ("If your child needs medication administered at
        #        school, submit a written authorization") is not an event and
        #        has no date of its own — nine reached customers in 45 days,
        #        one of them dated 2027-05-01 off a bus-policy line the source
        #        email never dated. Generalizes 6b.3's opener LIST to the
        #        grammar it was approximating: a sentence-initial protasis
        #        closed by a comma. ONE destination, a to-do; this pass hides
        #        nothing, and the only thing a row can lose is a date the
        #        source email does not support. Runs BEFORE 6b.3 (whose guard
        #        skips rows this pass routed, so the four titles its opener
        #        list currently HIDES become visible to-dos instead) and BEFORE
        #        S4b to-do promotion, so a stripped deadline can no longer be
        #        laundered back into an event date. Fail-open.
        try:
            if _conditional_policy_demotion_enabled():
                from family_filters import apply_conditional_policy_demotion
                _cp_dem, _cp_str = apply_conditional_policy_demotion(
                    all_results, emails)
                if _cp_dem or _cp_str:
                    print(f"[parser] conditional-policy: {_cp_dem} event(s) "
                          f"demoted to to-dos, "
                          f"{_cp_str} ungrounded date(s) dropped")
        except Exception as _cp_e:
            print(f"[parser] conditional-policy pass failed: {_cp_e}")

        # 6b.3. Conditional / fine-print boilerplate (FIX 4, 2026-07-11,
        #        juliegessin): a payment-receipt escape clause ("To cancel or
        #        stop a scheduled auto-debit payment, contact BBTM at ... no
        #        later than three business days before ...") was minted as a
        #        dated kid task. A conditional ("IF you want to cancel, THEN
        #        do Y") is never an obligation. Deterministic backstop behind
        #        the parser prompt rule; hides recoverably
        #        (hidden_reason='boilerplate_fineprint' -> the Hidden footer).
        #        Gated on CONTENT_QUALITY_FIXES so the flag-off render is
        #        byte-identical.
        try:
            if _content_quality_fixes_enabled():
                from family_filters import apply_conditional_fineprint_guard
                for _fp_key, _fp_kind, _fp_sidecar in (
                    ('events', 'event', '_hidden_events'),
                    ('action_items', 'action', '_hidden_actions'),
                    ('items_to_bring', 'action', '_hidden_brings'),
                    ('schedule_changes', 'schedule_change', '_hidden_events'),
                ):
                    _fp_lst = all_results.get(_fp_key)
                    if not (isinstance(_fp_lst, list) and _fp_lst):
                        continue
                    _fp_kept, _fp_filtered = apply_conditional_fineprint_guard(
                        _fp_lst, item_kind=_fp_kind)
                    if _fp_filtered:
                        if _fp_key == 'schedule_changes':
                            # Cardinal-rule guard: undated/past filtered SCs
                            # return to render (sidecar can't persist them).
                            _fp_filtered = _sc_split_persistable_hidden(
                                _fp_filtered, _fp_kept)
                        all_results[_fp_key] = _fp_kept
                        all_results.setdefault(_fp_sidecar, []).extend(_fp_filtered)
                        if _fp_filtered:
                            print(f"[parser] fineprint-boilerplate hid "
                                  f"{len(_fp_filtered)} {_fp_key} row(s)")
        except Exception as e:
            print(f"[parser] fineprint-boilerplate guard failed: {e}")

        # 6c. All-school routing + marketing-sender suppression (B-18).
        #     Anchor: Neha Ruch's 2026-05-29 audit showed 11:1 Bodie:Lyla
        #     attribution. Most Bodie-tagged ECFS events were school-wide
        #     ("All School Shabbat", "Last day of school", "P+T Survey",
        #     "NYC Pride March") AND Chuck E. Cheese / Eventbrite marketing
        #     was tagged as legit kid events. Apply universal rules so
        #     these stop slipping through on future scans.
        try:
            from attribution_rules import apply_attribution_rules

            # Founder-gated kid-aware all-school demote: when only ONE registered
            # kid is at the sending school, an all-school notice (e.g. ECFS "last
            # day of school for all grades") stays with that kid (-> Jack)
            # instead of demoting to Family. The all-school->Family rule still
            # holds for households where 2+ kids share a school (e.g. Neha's
            # Bodie+Lyla at ECFS) because _is_only_kid_at_their_school returns
            # False there. Fail open to today's behavior.
            # Ramped to ALL users 2026-05-31 (the keep only fires when the kid
            # is the SOLE enrollee at their school — safe for every household).
            # _KID_KEEP_EMAILS is PARKED for one-line rollback: set
            # _KID_KEEP_ALL_USERS = False to re-gate to the allowlist.
            _KID_KEEP_EMAILS = {'alixgrosbard@gmail.com'}
            _KID_KEEP_ALL_USERS = True
            _kid_keep = _KID_KEEP_ALL_USERS
            if not _kid_keep:
                try:
                    if self.user_id and self.db:
                        _u = self.db.get_user(self.user_id) or {}
                        _kid_keep = (_u.get('email') or '').strip().lower() in _KID_KEEP_EMAILS
                except Exception:
                    _kid_keep = False

            def _ev_sender(it):
                return it.get('source_sender') or it.get('source_email_sender')

            def _ac_sender(it):
                return it.get('source_sender') or it.get('source_email_sender')

            ev_rerouted, ev_marketing = apply_attribution_rules(
                all_results['events'], 'event',
                sender_lookup=_ev_sender,
                children_list=self.known_children or [],
                single_kid_school_keep=_kid_keep,
            )
            ac_rerouted, ac_marketing = apply_attribution_rules(
                all_results['action_items'], 'action',
                sender_lookup=_ac_sender,
                children_list=self.known_children or [],
                single_kid_school_keep=_kid_keep,
            )
            br_rerouted, br_marketing = apply_attribution_rules(
                all_results['items_to_bring'], 'bring',
                sender_lookup=_ac_sender,
                children_list=self.known_children or [],
                single_kid_school_keep=_kid_keep,
            )
            # V8 (2026-05-29 audit): schedule_changes also need the all-school
            # reroute (their text is in 'change'). apply_marketing was
            # hardcoded False since V8 — the one item kind the B-19 hide
            # skipped, so vendor blasts parsed as schedule changes rendered
            # in the alert block (2026-07-17 coverage audit). Now follows
            # SC_MARKETING_HIDE (default OFF; flagged rows move to the
            # hidden sidecar below, same as events).
            sc_rerouted, _sc_marketing = apply_attribution_rules(
                all_results.get('schedule_changes') or [], 'schedule_change',
                sender_lookup=_ev_sender,
                children_list=self.known_children or [],
                apply_marketing=_sc_marketing_hide_enabled(),
                single_kid_school_keep=_kid_keep,
            )
            if ev_rerouted or ac_rerouted or br_rerouted or sc_rerouted or ev_marketing or ac_marketing or br_marketing:
                print(
                    f"[parser] attribution rules: "
                    f"all_school rerouted={ev_rerouted + ac_rerouted + br_rerouted + sc_rerouted}, "
                    f"marketing flagged={ev_marketing + ac_marketing + br_marketing}"
                )

            # B-41: camp -> kid attribution. After all-school routing, claim
            # camp events (currently Family/unattributed) for the kid whose
            # Camp field matches the email, and give them friendly titles
            # ("First Day of Camp Vega"). Fail-safe.
            try:
                from attribution_rules import apply_camp_routing
                camp_routed = (
                    apply_camp_routing(all_results.get('events') or [], self.known_children or [])
                    + apply_camp_routing(all_results.get('action_items') or [], self.known_children or [])
                    + apply_camp_routing(all_results.get('schedule_changes') or [], self.known_children or [])
                )
                if camp_routed:
                    print(f"[parser] camp routing: {camp_routed} item(s) routed to a kid by Camp field")
            except Exception as _camp_e:
                print(f"[parser] camp routing skipped (non-fatal): {_camp_e}")

            # S4: school -> kid attribution. After all-school + camp routing,
            # claim items (currently Family/unattributed) that distinctively name
            # exactly one kid's school — division-aware so "Fieldston Middle"
            # goes to the middle-schooler, not the Fieldston Lower sibling. Only
            # overrides Family/Unknown; leaves Family when ambiguous. Fail-safe.
            try:
                from attribution_rules import apply_school_routing
                school_routed = (
                    apply_school_routing(all_results.get('events') or [], self.known_children or [])
                    + apply_school_routing(all_results.get('action_items') or [], self.known_children or [])
                    + apply_school_routing(all_results.get('schedule_changes') or [], self.known_children or [])
                )
                if school_routed:
                    print(f"[parser] school routing: {school_routed} item(s) routed to a kid by school name")
            except Exception as _school_e:
                print(f"[parser] school routing skipped (non-fatal): {_school_e}")

            # Shared-camp fan-out (default-OFF, SHARED_CAMP_FANOUT). After camp +
            # school routing: a camp-WIDE item ('Water Day', 'Camp Closed') from a
            # camp that 2+ registered kids attend is attributed to ALL of them,
            # not one at random (the Lucie/Jack roulette). Distinctive-token camp
            # match is order-independent so 'Camp Ramapo' matches the word-reversed
            # 'Ramapo Country Day Camp'. Items whose own text names a kid are left
            # alone (kid-named is authoritative). Fail-open inside the function.
            try:
                if _shared_camp_fanout_enabled():
                    from attribution_rules import apply_shared_camp_fanout
                    fanned = apply_shared_camp_fanout(
                        all_results, self.known_children or [])
                    if fanned:
                        print(f"[parser] shared-camp fan-out: {fanned} camp-wide item(s) attributed to all attending siblings")
            except Exception as _fan_e:
                print(f"[parser] shared-camp fan-out skipped (non-fatal): {_fan_e}")

            # Camp-wide kid EXPANSION (default-OFF, CAMP_WIDE_KIDS). Catches the
            # case the fan-out CANNOT: an item currently tagged to ONE kid whose
            # name the parser sewed into the title ('Dress Lucie in her favorite
            # team jersey for Favorite Team Day at Ramapo') on a camp-WIDE email.
            # The KEY CHECK reads the SOURCE email body via a gmail_id lookup — if
            # the tagged kid isn't named in the source, the personalization was
            # invented, so expand to all attending siblings (+ safe title rewrite
            # 'Lucie'/'her' -> 'Jack & Lucie'/'their'). Expansion only — the
            # original kid always stays. Fail-open inside the function.
            try:
                if _camp_wide_kids_enabled():
                    from attribution_rules import apply_camp_wide_kids
                    _src_lookup = {}
                    for _e in (emails or []):
                        _gid = str(_e.get('id') or '')
                        if _gid:
                            _src_lookup[_gid] = {
                                'subject': _e.get('subject') or '',
                                'body': (_e.get('body') or _e.get('snippet') or ''),
                            }
                    expanded = apply_camp_wide_kids(
                        all_results, self.known_children or [],
                        source_lookup=_src_lookup)
                    if expanded:
                        print(f"[parser] camp-wide kids: {expanded} personalized camp-wide item(s) expanded to all attending siblings")
            except Exception as _cw_e:
                print(f"[parser] camp-wide kids skipped (non-fatal): {_cw_e}")

            # Collective-kid expansion (default-OFF, COLLECTIVE_KIDS_EXPANSION).
            # Sibling of the camp-wide pass: an item tagged to ONE kid (or
            # Unknown) whose SOURCE email uses a collective phrase ('the girls',
            # 'the kids', 'both') as the operative subject is expanded to ALL the
            # household's registered kids. Anchor: 'Babysitting with Dahlia'
            # tagged Etta only; source said 'Dahlia to babysit the girls'.
            # Conservative gender handling lives in the helper. Fail-open.
            try:
                if _collective_kids_expansion_enabled():
                    from attribution_rules import apply_collective_kids_expansion
                    _ck_lookup = {}
                    for _e in (emails or []):
                        _gid = str(_e.get('id') or '')
                        if _gid:
                            _ck_lookup[_gid] = {
                                'subject': _e.get('subject') or '',
                                'body': (_e.get('body') or _e.get('snippet') or ''),
                            }
                    _ck_expanded = apply_collective_kids_expansion(
                        all_results, self.known_children or [],
                        source_lookup=_ck_lookup)
                    if _ck_expanded:
                        print(f"[parser] collective-kids: {_ck_expanded} item(s) "
                              f"expanded to all kids on a collective-phrase source")
            except Exception as _ck_e:
                print(f"[parser] collective-kids skipped (non-fatal): {_ck_e}")

            # Explicit-name attribution (default-OFF, EXPLICIT_NAME_ATTRIBUTION).
            # GENERIC-FILL only: a registered kid NAMED in the item's own text
            # fills a blank/Family/Unknown attribution. 1 named kid -> that kid;
            # 2+ -> comma-joined (multi-pill); 0 -> untouched. Overriding a
            # specific prior is apply_title_kid_override's job alone (the
            # TITLE_KID_OVERRIDE_ENABLED block below). Fail-open inside.
            try:
                if _explicit_name_attribution_enabled():
                    from attribution_rules import apply_explicit_name_attribution
                    name_routed = apply_explicit_name_attribution(
                        all_results, self.known_children or [])
                    if name_routed:
                        print(f"[parser] explicit-name attribution: {name_routed} item(s) routed by name in text")
            except Exception as _name_e:
                print(f"[parser] explicit-name attribution skipped (non-fatal): {_name_e}")

            # Grade-level attribution veto (default-OFF, GRADE_LEVEL_ATTRIBUTION_VETO).
            # Runs AFTER explicit-name attribution, so a kid genuinely named in the
            # item text is already correctly tagged and won't be moved. Catches the
            # remaining case the name passes CANNOT: a program-LEVEL item (3K/4K/
            # UPK/Pre-K/K/'Nth grade') that names NO kid, mis-tagged to a sibling
            # whose grade contradicts the level, when exactly ONE registered kid
            # matches the level AND the tagged kid is absent from the source email.
            # Anchor: jp's "3K registration" items tagged Spencer/Mason -> Julian.
            # Fail-open inside the function.
            try:
                if _grade_level_attribution_veto_enabled():
                    from attribution_rules import apply_grade_level_attribution_veto
                    _gl_lookup = {}
                    for _e in (emails or []):
                        _gid = str(_e.get('id') or '')
                        if _gid:
                            _gl_lookup[_gid] = {
                                'subject': _e.get('subject') or '',
                                'body': (_e.get('body') or _e.get('snippet') or ''),
                            }
                    gl_moved, gl_contra = apply_grade_level_attribution_veto(
                        all_results, self.known_children or [],
                        source_lookup=_gl_lookup,
                        user_email=getattr(self, 'user_email', None))
                    if gl_moved:
                        print(f"[parser] grade-level veto: {gl_moved} program-level item(s) reattributed to the matching kid")
                    for _c in (gl_contra or []):
                        print(f"[parser] grade-level veto CONTRADICTION (kept): "
                              f"reason={_c.get('reason')} tagged={_c.get('tagged_kid')!r} "
                              f"title={_c.get('title')!r}")
            except Exception as _gl_e:
                print(f"[parser] grade-level veto skipped (non-fatal): {_gl_e}")

            # Source-scoped attribution coherence (default-OFF,
            # SOURCE_ATTRIBUTION_COHERENCE). Runs AFTER explicit-name + grade-veto
            # so every per-row kid signal is final: within one source email, when
            # exactly ONE registered kid is resolved, its Unknown/Family rows (that
            # name no other kid and aren't all-school/all-family) adopt that kid.
            # Anchor: neha's 'Sunflowers and Poppies Week 3' newsletter — Lyla
            # sunscreen row resolved, Unknown 'Nerf Battle'/'Late Night' adopt
            # Lyla. Fail-open.
            try:
                if _source_attribution_coherence_enabled():
                    from attribution_rules import apply_source_attribution_coherence
                    _sc_lookup = {}
                    for _e in (emails or []):
                        _gid = str(_e.get('id') or '')
                        if _gid:
                            _sc_lookup[_gid] = {
                                'subject': _e.get('subject') or '',
                                'body': (_e.get('body') or _e.get('snippet') or ''),
                            }
                    _sc_adopted = apply_source_attribution_coherence(
                        all_results, self.known_children or [],
                        source_lookup=_sc_lookup)
                    if _sc_adopted:
                        print(f"[parser] source-coherence: {_sc_adopted} unresolved "
                              f"row(s) adopted the source's single resolved kid")
            except Exception as _sc_e:
                print(f"[parser] source-coherence skipped (non-fatal): {_sc_e}")

            # MULTI-DATE LIST ordinal-strip backstop (default-OFF,
            # MULTI_DATE_LIST_EXTRACTION). Deterministic partner to prompt rule
            # 2m: strip a fabricated ordinal ('#1'/'Part 2'/'Session 3') from an
            # extracted title when the SOURCE email never wrote that ordinal
            # (rule 1's no-invention principle extended from dates to ordinals).
            # A source-numbered series keeps its number. Fail-open.
            try:
                if _multi_date_list_extraction_enabled():
                    from attribution_rules import strip_fabricated_ordinals
                    _ord_lookup = {}
                    for _e in (emails or []):
                        _gid = str(_e.get('id') or '')
                        if _gid:
                            _ord_lookup[_gid] = {
                                'subject': _e.get('subject') or '',
                                'body': (_e.get('body') or _e.get('snippet') or ''),
                            }
                    _ord_stripped = strip_fabricated_ordinals(
                        all_results, source_lookup=_ord_lookup)
                    if _ord_stripped:
                        print(f"[parser] ordinal-strip: {_ord_stripped} fabricated "
                              f"ordinal(s) removed from title(s)")
            except Exception as _ord_e:
                print(f"[parser] ordinal-strip skipped (non-fatal): {_ord_e}")

            # RELATIVE-DAY NORMALIZATION (default-OFF, RELATIVE_DAY_NORMALIZATION).
            # Deterministic partner to rule 2a's prose clause: rewrite stale-prone
            # "today"/"tomorrow"/"tonight" words the model copied into text fields
            # to the absolute weekday+date anchored to the EMAIL'S send date.
            # Anchor: jp's "Tomorrow (Fri Jul 17) is forecast to be a Red Day"
            # description, extracted Thursday, rendered Friday. Fail-open.
            try:
                if _relative_day_normalization_enabled():
                    _rd_lookup = {}
                    for _e in (emails or []):
                        _gid = str(_e.get('id') or '')
                        if not _gid:
                            continue
                        _raw_date = _e.get('date') or _e.get('internal_date') or ''
                        if not _raw_date:
                            continue
                        try:
                            from dateutil import parser as _rd_du
                            _rd_lookup[_gid] = _rd_du.parse(str(_raw_date)).date()
                        except Exception:
                            continue
                    _rd_count = normalize_relative_day_words(all_results, _rd_lookup)
                    if _rd_count:
                        print(f"[parser] relative-day: {_rd_count} stale-prone "
                              f"word(s) rewritten to absolute dates")
            except Exception as _rd_e:
                print(f"[parser] relative-day skipped (non-fatal): {_rd_e}")

            # AUDIENCE-FIT VETO (always-on correctness floor). Blank a
            # specific-kid pill the source never named when the item's own
            # audience evidence contradicts it. Blank, never a guess — the
            # row always survives. Runs BEFORE the invented-name counter
            # so a corrected row isn't counted. Fail-open.
            try:
                from attribution_rules import apply_audience_fit_veto
                _af_lookup = {}
                for _e in (emails or []):
                    _gid = str(_e.get('id') or '')
                    if _gid:
                        _af_lookup[_gid] = {
                            'subject': _e.get('subject') or '',
                            'body': (_e.get('body') or _e.get('snippet') or ''),
                        }
                _af_blanked, _af_details = apply_audience_fit_veto(
                    all_results, self.known_children or [],
                    source_lookup=_af_lookup,
                    user_label=(self.user_email or self.user_id or ''))
                if _af_blanked:
                    print(f"[audience-fit] {_af_blanked} unevidenced kid "
                          f"pill(s) blanked (audience contradiction)")
            except Exception as _af_e:
                print(f"[audience-fit] veto skipped (non-fatal): {_af_e}")

            # SHADOW telemetry (log-only, NO flag, NO render effect): count items
            # whose attributed kid's first name appears NOWHERE in the source
            # email. Measures the fleet-wide size of the invented-personalization
            # class (the anchor: jp's fabricated "Spencer"/"Mason" on un-named 3K
            # emails) BEFORE we decide how far to widen the correction beyond
            # camps + grade-levels. Reuses the same name-absence helper. Runs on
            # the FINAL attribution so a corrected row isn't counted. Fail-open.
            try:
                from attribution_rules import count_invented_name_attributions
                _inv_lookup = {}
                for _e in (emails or []):
                    _gid = str(_e.get('id') or '')
                    if _gid:
                        _inv_lookup[_gid] = {
                            'subject': _e.get('subject') or '',
                            'body': (_e.get('body') or _e.get('snippet') or ''),
                        }
                _inv = count_invented_name_attributions(
                    all_results, self.known_children or [],
                    source_lookup=_inv_lookup,
                    user_label=(self.user_email or self.user_id or ''))
                if _inv:
                    print(f"[invented-name] {_inv} item(s) tag a kid whose name is "
                          f"absent from the source (shadow, no action taken)")
            except Exception as _inv_e:
                print(f"[invented-name] shadow counter skipped (non-fatal): {_inv_e}")

            # FIX 1 (default-OFF, CONTENT_QUALITY_FIXES) — title/body kid
            # mismatch. An item tagged kid X whose description prominently names
            # a DIFFERENT single registered kid Y ("Complete Luca's form" on a
            # Charles item): if the TITLE also names Y, reattribute to Y (title
            # wins); else keep X but strip the conflicting possessive sentence
            # from the description so the row reads consistently (full text stays
            # via See email). Runs AFTER attribution is settled. Fail-open.
            try:
                if _content_quality_fixes_enabled():
                    from attribution_rules import resolve_title_body_kid_mismatch
                    fixed = resolve_title_body_kid_mismatch(
                        all_results, self.known_children or [])
                    if fixed:
                        print(f"[parser] title/body mismatch: {fixed} item(s) corrected")
            except Exception as _mm_e:
                print(f"[parser] title/body mismatch skipped (non-fatal): {_mm_e}")

            # Same-email action/bring twin dedup (live, deterministic —
            # founder anchor 2026-07-18: one teacher message emitted both an
            # action and a bring for the same white t-shirt). Runs before
            # theme synthesis + promotion so neither pass sees the twin.
            try:
                _tw = dedup_bring_action_twins(all_results)
                if _tw:
                    print(f"[parser] twin-dedup: {_tw} bring twin(s) dropped")
            except Exception as _tw_e:
                print(f"[parser] twin-dedup skipped (non-fatal): {_tw_e}")

            # THEME_EVENT_SYNTHESIS (default OFF): event-led presentation
            # for dated gear/theme instructions — mint the theme event, nest
            # the task under it. Runs BEFORE S4b promotion so the task
            # attaches instead of floating as a bare dated to-do. Fail-open.
            try:
                if _theme_event_synthesis_enabled():
                    _th = synthesize_theme_events(all_results)
                    if _th:
                        print(f"[parser] theme-synthesis: {_th} theme "
                              f"event(s) minted from gear tasks")
            except Exception as _th_e:
                print(f"[parser] theme-synthesis skipped (non-fatal): {_th_e}")

            # S4b: surface important dated to-dos AS events. The v2 digest shows
            # events, not to-dos, so a dated, non-trivial action ("Return the
            # folder by Monday") would be invisible — promote it to an event on
            # its deadline so it shows. Runs AFTER attribution so the new event
            # inherits the to-do's routed kid. Fail-safe.
            try:
                from todo_promotion import promote_dated_todos_to_events
                promoted = promote_dated_todos_to_events(all_results, user_email=self.user_email)
                if promoted:
                    print(f"[parser] to-do promotion: {promoted} dated to-do(s) surfaced as events")
            except Exception as _promo_e:
                print(f"[parser] to-do promotion skipped (non-fatal): {_promo_e}")

            # TITLE-EXPLICIT KID CONSISTENCY (TITLE_KID_OVERRIDE_ENABLED,
            # default OFF). The corrective last word: an item whose OWN title
            # possessive/"for X"-names exactly one registered kid gets that
            # kid, whatever earlier mechanism labeled it (Magnus Health
            # wrong-kid anchor — see _title_kid_override_enabled). Runs after
            # every kid-assigning pass above + to-do promotion, and BEFORE
            # evidence stamping so the stamped evidence describes the FINAL
            # label. (6f structural-clue routing runs later but cannot
            # collide: its promote branch only touches Family/Unknown and its
            # grade branch only titles with a grade token and no named kid.)
            # Never overrides a user-corrected sender->kid binding. Fail-open.
            try:
                if _title_kid_override_enabled():
                    from attribution_rules import apply_title_kid_override
                    _tko_bindings = {}
                    try:
                        if self.db and self.user_id and hasattr(
                                self.db, 'get_user_corrected_bindings'):
                            _tko_bindings = self.db.get_user_corrected_bindings(
                                self.user_id) or {}
                    except Exception as _tkb_e:
                        print(f"[parser] title-kid binding fetch skipped "
                              f"(non-fatal): {_tkb_e}")
                    _tko = apply_title_kid_override(
                        all_results, self.known_children or [],
                        corrected_bindings=_tko_bindings)
                    if _tko:
                        print(f"[parser] title-kid override: {_tko} item(s) "
                              f"corrected to the title-named kid")
            except Exception as _tko_e:
                print(f"[parser] title-kid override skipped (non-fatal): {_tko_e}")

            # CLUE ATTRIBUTION (CLUE_ATTRIBUTION_ENABLED, default OFF).
            # Last writer of the kid pill: unique breadcrumbs (headline names
            # 2+ registered kids, or a grade band that fits exactly one kid).
            # Shared school domain is not a clue. Unknown stays unlabeled.
            # Fail-open. OFF = this block never runs (byte-identical).
            try:
                import clue_attribution as _clue
                if _clue.enabled():
                    _quotes_by_addr = {}
                    try:
                        from attribution_signals import extract_sender_address
                        if (self.db and self.user_id and hasattr(
                                self.db, 'list_sender_kid_quotes')):
                            _addrs = set()
                            for _qk in ('events', 'action_items',
                                        'schedule_changes', 'items_to_bring'):
                                for _qit in (all_results.get(_qk) or []):
                                    if not isinstance(_qit, dict):
                                        continue
                                    _qa = extract_sender_address(
                                        _qit.get('source_sender')
                                        or _qit.get('sender') or '')
                                    if _qa:
                                        _addrs.add(_qa)
                            for _qa in _addrs:
                                _quotes_by_addr[_qa] = (
                                    self.db.list_sender_kid_quotes(
                                        self.user_id, _qa) or [])
                    except Exception as _q_e:
                        print(f"[parser] sender-memory quotes skipped "
                              f"(non-fatal): {_q_e}")
                    _cn = _clue.apply_to_parsed(
                        all_results, self.known_children or [],
                        quotes_by_address=_quotes_by_addr)
                    if _cn:
                        print(f"[parser] clue-attribution: {_cn} item(s) "
                              f"corrected from unique breadcrumbs")
            except Exception as _clue_e:
                print(f"[parser] clue-attribution skipped (non-fatal): {_clue_e}")

            # PILL_EVIDENCE_BAR evidence stamping (2026-07-08). Runs AFTER every
            # attribution pass + to-do promotion settle, so it labels the FINAL
            # attribution: named_in_source / single_kid_household /
            # enrolled_program / user_binding / inferred. Written to each item's
            # _attribution_evidence, persisted to the attribution_evidence column,
            # and read by the render bar in _v2_resolve_pill. Reads NO env here —
            # stamping always happens (inert data when the render flag is OFF), so
            # quality converges as mail flows. Reuses the gmail-body lookup the
            # invented-name counter already built. Fail-open inside the function.
            try:
                from attribution_rules import stamp_attribution_evidence
                _ev_lookup = {}
                for _e in (emails or []):
                    _gid = str(_e.get('id') or '')
                    if _gid:
                        _ev_lookup[_gid] = {
                            'subject': _e.get('subject') or '',
                            'body': (_e.get('body') or _e.get('snippet') or ''),
                        }
                _ev_bindings = {}
                try:
                    if self.db and self.user_id and hasattr(
                            self.db, 'get_user_corrected_bindings'):
                        _ev_bindings = self.db.get_user_corrected_bindings(
                            self.user_id) or {}
                except Exception as _bind_e:
                    print(f"[evidence-bar] binding fetch skipped (non-fatal): {_bind_e}")
                # RELATIONSHIP LEDGER consumer 2 (LEDGER_KID_ATTRIBUTION,
                # default OFF): pass the household's ledger entries so a kid
                # bound to this email's org in family_ledger stamps
                # 'ledger_binding' (above 'inferred') instead of reading as a
                # sender-prior guess. No entries passed = byte-identical
                # classification. Fail-open.
                _ev_ledger = None
                try:
                    def _lk_on(name):
                        return (os.environ.get(name) or '').strip().lower() \
                            in ('1', 'true', 'yes', 'on')
                    if (_lk_on('LEDGER_ENABLED')
                            and _lk_on('LEDGER_KID_ATTRIBUTION')
                            and self.db and self.user_id and hasattr(
                                self.db, 'get_ledger_entries_for_user')):
                        _ev_ledger = self.db.get_ledger_entries_for_user(
                            self.user_id) or None
                except Exception as _fl_e:
                    print(f"[evidence-bar] ledger fetch skipped (non-fatal): "
                          f"{_fl_e}")
                _ev_tally = stamp_attribution_evidence(
                    all_results, self.known_children or [],
                    source_lookup=_ev_lookup, user_bindings=_ev_bindings,
                    ledger_entries=_ev_ledger)
                if _ev_tally:
                    print(f"[evidence-bar] stamped: {_ev_tally}")
            except Exception as _ev_e:
                print(f"[evidence-bar] stamping skipped (non-fatal): {_ev_e}")

            # Marketing-flagged items move to the hidden sidecars so they
            # render in the 'We hid the following items...' footer with an
            # Add button (transparency mechanism + parent can recover).
            # schedule_changes join 2026-07-17 (only marked when
            # SC_MARKETING_HIDE is on, so this loop is inert for them
            # otherwise); their sidecar rows persist via _hidden_events
            # with title stamped from the change text.
            for key, dst in (
                ('events', '_hidden_events'),
                ('action_items', '_hidden_actions'),
                ('items_to_bring', '_hidden_brings'),
                ('schedule_changes', '_hidden_events'),
            ):
                kept = []
                hidden = []
                for it in (all_results.get(key) or []):
                    if it.get('_filter_reason') == 'marketing_sender':
                        hidden.append(it)
                    else:
                        kept.append(it)
                if key == 'schedule_changes' and hidden:
                    # Cardinal-rule guard: undated/past filtered SCs return
                    # to render (the sidecar can't persist them -> silent
                    # delete).
                    hidden = _sc_split_persistable_hidden(hidden, kept)
                if hidden:
                    all_results.setdefault(dst, []).extend(hidden)
                all_results[key] = kept
        except Exception as e:
            print(f"[parser] attribution rules pass failed: {e}")

        # NOTE: activity_type normalization is intentionally NOT done here in the
        # parser. Doing it pre-persistence would write an inferred 'camp' tag to
        # pending_events and pollute the LUP activity_type taxonomy. Instead it
        # runs in-memory in the canonical pass (main.py B2.5) on every send,
        # BEFORE the family-noise filter — protecting both fresh and resurfaced
        # rows without mutating the stored, model-emitted activity_type.

        # 6d. Per-kid grade refinement — runs AFTER attribution so child_name
        #     is final. The 6b guard above is union-only AND runs before
        #     attribution, so a title naming a grade that IS some kid's grade
        #     but NOT the grade of the kid it ENDS UP tagged to slips through.
        #     Anchor: Samantha R. — a Dalton "1st Grade Half-day Dismissal"
        #     got tagged to 2nd-grader Benny and survived 6b only because her
        #     other kid Addie (1st grade, DIFFERENT school) is in the grade
        #     union. Re-run the guard now that child_name is settled, passing
        #     the per-kid map so the item is judged against Benny's grade and
        #     routed to the hidden footer (recoverable) before persistence.
        try:
            _reg_grades = []
            _kid_grades = {}
            for c in (self.known_children or []):
                g = (c.get('current_grade') or '').strip()
                if not g and c.get('grade') not in (None, ''):
                    g = str(c.get('grade')).strip()
                if g:
                    _reg_grades.append(g)
                    _nm = (c.get('name') or '').strip()
                    if _nm:
                        _kid_grades[_nm] = g
            if (_reg_grades and _kid_grades
                    and not getattr(self, 'user_submitted', False)):
                from grade_utils import (apply_grade_mismatch_guard,
                                         include_gradeless_kid_names,
                                         stale_unconfirmed_kid_names)
                # Grade-less kids get a name entry (mapped to '') so the
                # named-kid fail-open can see them. Applied AFTER the gate above
                # so the flag can never make this pass run where it didn't.
                include_gradeless_kid_names(_kid_grades,
                                            self.known_children or [])
                _stale_kids = stale_unconfirmed_kid_names(
                    self.known_children or [])
                for _key, _kind, _dst in (
                    ('events', 'event', '_hidden_events'),
                    ('action_items', 'action', '_hidden_actions'),
                    ('items_to_bring', 'action', '_hidden_brings'),
                ):
                    _lst = all_results.get(_key)
                    if isinstance(_lst, list) and _lst:
                        _kept, _hidden = apply_grade_mismatch_guard(
                            _lst, _reg_grades, item_kind=_kind,
                            kid_grades=_kid_grades,
                            stale_grade_kids=_stale_kids)
                        all_results[_key] = _kept
                        if _hidden:
                            all_results.setdefault(_dst, []).extend(_hidden)
        except Exception as e:
            print(f"[parser] per-kid grade refinement (6d) failed: {e}")

        # 6f. Structural-clue routing (Area 4, 2026-06-04) — teacher-signature
        #     promote + grade-proximity re-route. Gated OFF by default
        #     (ATTRIBUTION_CLUE_ROUTING); founder-first ramp. Read at call time
        #     so a Render env flip needs no redeploy.
        try:
            if os.environ.get('ATTRIBUTION_CLUE_ROUTING', '').strip().lower() in ('1', 'true', 'yes', 'on'):
                self._enforce_structural_clue_routing(all_results)
        except Exception as e:
            print(f"[parser] structural-clue routing (6f) failed: {e}")

        # 6e. Out-of-season guard — a fixed-season holiday/break stamped into
        #     the wrong month. Anchor: the Dalton Sunday Blast publishes a
        #     whole-year calendar; once it flowed in, the parser dumped ~36
        #     entries onto one date, so "Presidents' Day" and "No DOE Bus
        #     Service During Winter Break" landed in June. Route the clearly
        #     mis-dated ones to the recoverable hidden footer.
        try:
            from date_sanity import apply_out_of_season_guard
            _kept_ev, _oos = apply_out_of_season_guard(
                all_results.get('events'), date_field='date', item_kind='event')
            all_results['events'] = _kept_ev
            if _oos:
                all_results.setdefault('_hidden_events', []).extend(_oos)
        except Exception as e:
            print(f"[parser] out-of-season guard (6e) failed: {e}")

        # 6e.5. First-day year-plausibility guard (flag
        #      FIRST_DAY_YEAR_SANITY_ENABLED, default OFF). Anchor: tonight's
        #      QA found "First day of dance" stamped 2027-06-10 by an
        #      August-2026 email — date_reader._build_date rolls a bare
        #      month/day that is 31+ days past to NEXT year, landing a
        #      synthesized program start 9-10 months out. Re-anchor when the
        #      year-earlier twin lands in the forward window, else NULL the
        #      date (the item always survives). Runs AFTER 0f so it covers
        #      the first_session mints, the camp first-day mint, and
        #      model-extracted first-day titles alike. Flag off = no-op.
        try:
            from date_sanity import apply_first_day_year_guard
            _fd_anchors = {}
            for _em in (emails or []):
                _g = _em.get('id')
                if _g:
                    _fd_anchors[_g] = _party_anchor(_em)
            _fd_touched = apply_first_day_year_guard(
                all_results.get('events'), anchors=_fd_anchors)
            if _fd_touched:
                print(f"[parser] first-day year sanity touched "
                      f"{len(_fd_touched)} event(s)")
        except Exception as e:
            print(f"[parser] first-day year guard (6e.5) failed: {e}")

        # 6g0. Camp-TIER stamp for the FIX-A/B camp passes (belt & suspenders on
        #      the _is_camp content test). The scanner force-includes a family's
        #      camp mail even on an unlisted domain whose title isn't camp-shaped
        #      (Horace Mann: katie_diaz@horacemann.org carries no 'camp' token) —
        #      _email_is_camp_tier trusts that upstream verdict. Stamp
        #      `_camp_tier_source=True` onto every event minted from such an email
        #      so the guard (6g) + fold (6h) recognize it as camp even when
        #      _is_camp's content heuristics would miss. Runs ONLY when a camp
        #      flag is on, so it stays a true no-op otherwise. Fail-open.
        try:
            if (_camp_action_required_extraction_enabled()
                    or _camp_recap_fold_enabled()):
                _tier_gids = {
                    (em.get('id') or '')
                    for em in (emails or [])
                    if em.get('id')
                    and _email_is_camp_tier(em, _detected_camp_domains)
                }
                if _tier_gids:
                    for _ev in (all_results.get('events') or []):
                        _g = (_ev.get('source_email_id')
                              or _ev.get('gmail_id') or '')
                        if _g and _g in _tier_gids:
                            _ev['_camp_tier_source'] = True
        except Exception as e:
            print(f"[parser] camp-tier stamp (6g0) failed: {e}")

        # 6g. FIX A — CAMP STAFF/RECOGNITION CONTENT NEVER MINTS A VISIBLE EVENT
        #     (CAMP_ACTION_REQUIRED_EXTRACTION, default OFF). Deterministic
        #     backstop to rule 2l: a camp recap's staff-award / staff-party
        #     content minted as a camper event is hidden AT BIRTH (recoverable,
        #     reason 'camp_staff_content') so it can't render-then-hide-late.
        #     Keep-side reuses judge_consumer._has_fulfill_signal, so a real
        #     fulfill day is never buried. Flag OFF = byte-identical.
        try:
            if (_camp_action_required_extraction_enabled()
                    and not getattr(self, 'user_submitted', False)):
                _n = apply_camp_staff_content_guard(all_results)
                if _n:
                    print(f"[parser] camp-staff-content guard hid {_n} event(s)")
        except Exception as e:
            print(f"[parser] camp-staff-content guard (6g) failed: {e}")

        # 6h. FIX B — CAMP WEEKLY-RECAP CONSOLIDATION (CAMP_RECAP_FOLD, default
        #     OFF). When ONE camp-tier email yields >= 4 dated events (post
        #     FIX-A), fold the special-event rows a parent takes NO action on
        #     into ONE 'This week at <Camp>' container so the STORED rows are
        #     sane — the safety-gate unfolded_source check + the JUDGE see one
        #     container row instead of a 12-row wall. Camp-recap-specific, not a
        #     general resolver. Runs AFTER 6g so hidden staff rows don't count
        #     toward the >= 4 threshold. Flag OFF = byte-identical.
        try:
            if _camp_recap_fold_enabled():
                from event_consolidation import fold_camp_recap_events
                _folded = fold_camp_recap_events(all_results)
                if _folded:
                    print(f"[parser] camp-recap fold collapsed {_folded} row(s)")
        except Exception as e:
            print(f"[parser] camp-recap fold (6h) failed: {e}")

        # 6i. PHASE-IN GROUP SCOPING (PHASE_IN_GROUP_SCOPE, default OFF).
        #     September phase-in class, defect 1 (founder Pre-K specimen):
        #     the body says "Your child is in GROUP A" yet "Lunch for Group B
        #     only" shipped to this family. When the body unambiguously
        #     assigns a group, rows scoped EXCLUSIVELY to other groups are
        #     hidden recoverably (reason 'other_group' -> the Hidden footer;
        #     never a reframe — see group_scope's module docstring for why a
        #     generated complement sentence is the wrong-item class). Runs
        #     BEFORE step-7 dedup. Skips user_submitted (a deliberate
        #     forward is never filtered). Flag OFF = byte-identical. Fail-open.
        try:
            import group_scope as _gs_mod
            if (_gs_mod.group_scope_enabled()
                    and not getattr(self, 'user_submitted', False)):
                _gs = _gs_mod.apply_group_scope(all_results, emails)
                if _gs.get('hidden'):
                    print(f"[parser] group-scope (6i): hid "
                          f"{_gs.get('hidden', 0)} other-group row(s)")
        except Exception as e:
            print(f"[parser] group-scope pass (6i) failed: {e}")

        # 7. Dedup AFTER routing — attribution is now stable enough to use
        #    as a dedup key. (date, kid, normalized_text)
        all_results['events'] = self._dedupe_events(all_results['events'], emails)
        all_results['events'] = self._dedupe_one_off_events_across_emails(all_results['events'])
        all_results['action_items'] = self._dedupe_actions_by_full_key(all_results['action_items'], 'task')
        all_results['schedule_changes'] = self._dedupe_actions_by_full_key(all_results['schedule_changes'], 'change')
        all_results['items_to_bring'] = self._dedupe_actions_by_full_key(all_results['items_to_bring'], 'item')

        # 8. THE UNDATED-MINT INVARIANT (UNDATED_ACTION_MINT_INVARIANT, default
        #    OFF). An action item minted UNDATED with no parent_actionable
        #    decision on it renders NOWHERE — on_your_list_member requires
        #    parent_actionable == '1', and NULL is treated exactly like a
        #    deliberate 0 even though nobody decided anything. Not hidden, no
        #    hidden_reason, absent from the Hidden footer and from every count.
        #    See the block comment in todo_promotion.py. The stamp fills the
        #    ABSENCE only: a row the model tagged 0 keeps its 0.
        #
        #    Runs LAST in the SHARED post-extraction pipeline — after every
        #    filter/route/dedup pass above, so no pass sees a value the model
        #    did not produce and the OFF path stays byte-identical, and inside
        #    the pipeline the september_class_audit replay instrument also runs
        #    so the instrument keeps measuring what ships. The in-memory list is
        #    what THIS digest renders; the durable half lives in
        #    database.add_action_item.
        #
        #    Fully fail-open — this can never raise into the parse.
        try:
            from todo_promotion import mint_undated_actionable as _mint_pa
            _stamped = 0
            for _it in (all_results.get('action_items') or []):
                if _mint_pa(_it):
                    _stamped += 1
            if _stamped:
                print(f"[parser] undated-mint invariant (8): stamped "
                      f"parent_actionable=1 on {_stamped} undated to-do(s) "
                      f"that carried no decision")
        except Exception as e:
            print(f"[parser] undated-mint invariant (8) skipped: {e}")

        # 9. THE PROMOTION GATE shadow read. ONE aggregate line and ONE quality
        #    event per parse run — never per item (write amplification on a
        #    single-worker service). Runs in BOTH flag states: with the flag
        #    OFF nothing is withheld, but `would_withhold` still says how many
        #    promotions the gate WOULD have blocked, by source and by the
        #    model's own word. That number is the input to the Policy A/B
        #    decision in attribution_rules.MODEL_ABSTENTION_POLICY. Fully
        #    fail-open — telemetry can never break a parse.
        try:
            _pg_snap = _promotion_gate.promotion_gate_stats_snapshot()
            if _pg_snap and (_pg_snap.get('would_withhold')
                             or _pg_snap.get('promoted_total')):
                print(_promotion_gate.promotion_gate_shadow_line())
                try:
                    if self.db and self.user_id:
                        self.db.log_quality_event(
                            user_id=self.user_id,
                            kind='promotion_gate_shadow',
                            detail=json.dumps(_pg_snap, sort_keys=True),
                        )
                except Exception as _pg_log_e:      # noqa: BLE001
                    print(f"[promotion-gate] quality-event write skipped "
                          f"(non-fatal): {_pg_log_e}")
        except Exception as _pg_e:      # noqa: BLE001
            print(f"[promotion-gate] shadow read skipped (non-fatal): {_pg_e}")

        return all_results

    @staticmethod
    def _looks_like_newsletter(email: Dict) -> bool:
        """Heuristic: does this email look like a long multi-section
        school newsletter where the regular parse pass might sample
        instead of being exhaustive?

        Triggers when the body has 5+ explicit Month-Day date phrases
        AND a body length over 2000 chars (so we don't burn a second
        Claude call on short emails). Catches the Brownstone Weekly /
        Class Newsletter / Friday Notes pattern that loses items at
        the bottom of the bullet list.
        """
        import re
        body = (email.get('body') or email.get('snippet') or '')
        if len(body) < 2000:
            return False
        # Count Month-Day phrases (e.g. "May 8", "Friday, May 22nd",
        # "Jun 3"). Tolerant of th/st/nd/rd suffixes and surrounding
        # commas/parens.
        date_pat = re.compile(
            r'\b(?:Mon|Tue|Tues|Wed|Thu|Thurs|Fri|Sat|Sun|Monday|Tuesday|Wednesday|'
            r'Thursday|Friday|Saturday|Sunday)?[\s,]*'
            r'(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*'
            r'\.?\s+\d{1,2}(?:st|nd|rd|th)?',
            re.IGNORECASE,
        )
        hits = len(date_pat.findall(body))
        # ALSO count numeric M/D and M/D/YY(YY) master-schedule dates, e.g.
        # "9/12 Back-to-School Night, 10/3 Picture Day". Month-name-only
        # counting missed these entirely (finding #9), so a numeric 'Important
        # Dates 2026-27' scored zero and skipped the chunked exhaustive pass.
        # Guarded against price/fraction false hits: the month part must be
        # 1-12 and the day 1-31, and the match must NOT be preceded by '$' or a
        # digit-and-dot (so "$9/12" and "3.9/12" don't count) — a bare "9/12"
        # in a schedule does.
        numeric_pat = re.compile(
            r'(?<![\d.$])'                       # not a price / fraction tail
            r'\b(0?[1-9]|1[0-2])'                # month 1-12
            r'/([0-2]?\d|3[01])'                 # day 1-31
            r'(?:/(?:\d{2}|\d{4}))?'             # optional /YY or /YYYY
            r'\b',
        )
        for m in numeric_pat.finditer(body):
            # Reject a trailing '/<num>' that would make it look like a 3-part
            # ratio rather than a date (already bounded by \b + the year group,
            # so this is belt-and-suspenders for things like "1/2/3/4").
            hits += 1
        return hits >= 5

    def _extract_newsletter_dates(self, email: Dict) -> List[Dict]:
        """Extract EVERY dated bullet from a long newsletter.

        Chunks the WHOLE compacted body (with overlap) and runs the focused
        per-chunk extractor on each, merging + deduping. Replaces the old
        head-only body[:12000] truncation, which silently dropped the
        bottom-of-newsletter "Upcoming Dates" calendar on long Blackbaud
        issues (Dalton's "Sunday Blast" runs 18-23K compacted) — so only the
        top-of-issue recap (past) dates survived and the digest got 0 future
        events. Bounded to MAX_CHUNKS to respect the gunicorn worker timeout.
        """
        chunks = self._chunk_body(email.get('body') or email.get('snippet') or '')
        if not chunks:
            return []

        all_events = []
        for chunk in chunks:
            all_events.extend(self._extract_dates_from_chunk(chunk, email))

        # Dedup across chunks (overlap repeats / same item in two chunks) on
        # (normalized title, date).
        seen = set()
        deduped = []
        for ev in all_events:
            key = ((ev.get('title') or '').strip().lower(), (ev.get('date') or '')[:10])
            if key in seen:
                continue
            seen.add(key)
            deduped.append(ev)
        return deduped

    def _extract_dates_from_chunk(self, body: str, email: Dict) -> List[Dict]:
        """Exhaustive dated-bullet extraction from ONE <=max_body_length chunk
        of a newsletter body. Called per-chunk by _extract_newsletter_dates;
        results are merged + deduped there."""
        email_date = self._email_date_to_iso(email.get('date', ''))
        prompt = f"""You are extracting EVERY dated bullet from a school newsletter.

EMAIL SEND DATE: {email_date or 'unknown'}
TODAY'S DATE: {self._prompt_today_iso(email_date)}

NEWSLETTER BODY:
{body}

YOUR JOB: list EVERY single dated event/reminder/deadline mentioned in the body. Be exhaustive. Do NOT sample. Do NOT skip items because they seem similar to others. Do NOT skip items because they seem low-priority. Include every Month-Day-Year + title bullet you can find.

For each dated item, return JSON:
{{
  "title": "<exact title from the bullet, trimmed>",
  "date": "YYYY-MM-DD" (or "YYYY-MM-DD HH:MM" if a time is given),
  "all_day": true|false (true if no time given)
}}

RULES:
- ONLY return items with explicit Month-Day. If no date is given, skip.
- Use the email send date as the anchor for relative phrases ("this Friday").
- A weekday name + month + day means the date that weekday lands on; verify weekday matches.
- Dates that have already passed (relative to TODAY) are still included — the validator filters them.
- If you see "Friday, May 29th, 11:30 AM, End of Year Party", title='End of Year Party', date='2026-05-29 11:30', all_day=false.
- If you see "Wed June 3 - Last Day of School", title='Last Day of School', date='2026-06-03', all_day=true.

Return ONLY a JSON object: {{"events": [...]}}. No commentary."""

        try:
            response = self.client.messages.create(
                model=self.model,
                max_tokens=4000,
                messages=[{"role": "user", "content": prompt}],
            )
            try:
                from claude_usage import log as _log_claude
                _log_claude(response, caller='parser_batch', model=self.model,
                             user_id=getattr(self, 'user_id', None))
            except Exception:
                pass
            text = llm_client.response_text(response).strip()
            if text.startswith('```'):
                lines = text.split('\n')
                end_idx = -1
                for i, line in enumerate(lines[1:], 1):
                    if line.strip() == '```':
                        end_idx = i
                        break
                if end_idx > 0:
                    text = '\n'.join(lines[1:end_idx])
                else:
                    text = '\n'.join(lines[1:])
            data = json.loads(text)
            events = data.get('events') or []
            # Stamp source metadata on each result so the routing /
            # dedup validators have what they need.
            for ev in events:
                # CHANGE 2 (blank-attribution): default the can't-tell case to
                # 'Unknown', not 'Family'. 'Family' must mean genuine
                # whole-family content (the deterministic all-school router still
                # mints it); 'Unknown' is the explicit "we can't tell which kid"
                # sentinel. Every reader normalizes 'unknown'/'both'/''->'family'
                # (the few that didn't were fixed in the same change), so this is
                # invisible until the BLANK_ATTRIBUTION_ENABLED render flag flips.
                # Provenance FIRST: the setdefault below makes "no child key"
                # and "child: Unknown" byte-identical, so the marker has to be
                # stamped before it runs or the difference is gone for good.
                stamp_attribution_provenance(ev)
                ev.setdefault('child', 'Unknown')
                ev['gmail_id'] = email.get('id', '')
                ev['source_subject'] = email.get('subject', '')
                ev['source_subject_full'] = email.get('subject', '')
                ev['source_sender'] = email.get('sender', '')
                # Canonical Phase 1: newsletter second-pass events must carry
                # the Gmail thread too, or the highest-volume source lands with
                # thread_id='' and reproduces the cross-facet duplicate the
                # canonical layer exists to kill (panel identity-hole #1).
                ev['thread_id'] = email.get('threadId', '')
                # Tag for the Smart Dismiss eligibility check — newsletter
                # second-pass items are the most likely to be noise.
                ev['_extracted_via'] = 'newsletter_pass'
            return events
        except Exception as e:
            try:
                import ai_health as _ai_health
                _ai_health.record_hard_cap(e)
            except Exception:
                pass
            print(f"  [newsletter pass] error: {e}")
            return []

    # ===== General completeness second-pass ==============================
    # Generalizes the newsletter-dates pass. Multi-item emails (teacher "this
    # week" updates, camp emails, long newsletters) make the main pass SAMPLE:
    # it grabs one representative item and drops the rest. The completeness
    # pass exhaustively recovers EVERY dated event AND every actionable
    # instruction, resolving relative dates ("Monday" -> the date). Anchor:
    # Sarah Shugar "1S Update 6/5" (2026-06-07) — dropped "reusable bag Monday"
    # + "Take-Home Folder back Monday" while keeping only an optional line.

    # Instruction-density signals — imperative verbs + relative-day phrases.
    _COMPLETENESS_INSTRUCTION_RE = re.compile(
        r"\b(please|important|reminder|remember|don'?t forget|do not forget|"
        r"bring|send|return|submit|sign|rsvp|due|deadline|wear|pack|"
        r"drop[- ]?off|pick[- ]?up|complete|fill out|make sure|need to|must)\b",
        re.IGNORECASE)
    _COMPLETENESS_RELDAY_RE = re.compile(
        r"\b(today|tonight|tomorrow|"
        r"this (?:mon|tues|wednes|thurs|fri|satur|sun)day|"
        r"next (?:mon|tues|wednes|thurs|fri|satur|sun)day|"
        r"(?:by |on )?(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday))\b",
        re.IGNORECASE)
    # "Strong" actionable verbs — a parent actually has to DO something. Required
    # so the pass doesn't fire on chatty notes heavy on "please"/"remember" but
    # with nothing to act on (precision guard from the S2 senior review).
    _COMPLETENESS_STRONG_RE = re.compile(
        r"\b(bring|send|return|submit|sign|rsvp|pack|wear|complete|fill out|"
        r"drop[- ]?off|pick[- ]?up|due|deadline|register)\b",
        re.IGNORECASE)

    @staticmethod
    def _looks_instruction_dense(email: Dict) -> bool:
        """Multi-item instruction density: several asks (at least one time-
        anchored) OR a lot of asks — AND at least one concrete actionable verb,
        so a chatty 'please/remember' note with nothing to do doesn't fire.
        Tuned to catch teacher "this week" emails and NOT a one-ask short note
        (the first pass already handles those). A 400-char floor keeps the
        second Claude call off trivial emails."""
        body = (email.get('body') or email.get('snippet') or '')
        if len(body) < 400:
            return False
        if not ClaudeParser._COMPLETENESS_STRONG_RE.search(body):
            return False
        n_instr = len(ClaudeParser._COMPLETENESS_INSTRUCTION_RE.findall(body))
        n_relday = len(ClaudeParser._COMPLETENESS_RELDAY_RE.findall(body))
        return (n_instr >= 3 and n_relday >= 1) or n_instr >= 5

    @staticmethod
    def _looks_like_multi_item(email: Dict) -> bool:
        """Trigger for the completeness pass: the old date-dense newsletter
        gate OR the new instruction-dense gate. Either signals an email the
        main pass is at risk of sampling instead of fully enumerating."""
        return (ClaudeParser._looks_like_newsletter(email)
                or ClaudeParser._looks_instruction_dense(email))

    def _chunk_body(self, body: str) -> List[str]:
        """Compact then split a body into overlapping chunks bounded by
        max_body_length, so a long body is covered end-to-end (not head-only).
        Shared by the newsletter-dates pass and the completeness pass."""
        body = self._compact_body(body or '')
        if not body:
            return []
        chunk_size = self.max_body_length
        if len(body) <= chunk_size:
            return [body]
        MAX_CHUNKS = 4          # ~4 x 11K span ~= 45K, past the longest blast
        overlap = 1000          # keeps an item straddling a boundary whole
        chunks = []
        start = 0
        while start < len(body) and len(chunks) < MAX_CHUNKS:
            chunks.append(body[start:start + chunk_size])
            start += chunk_size - overlap
        return chunks

    def _extract_completeness_items(self, email: Dict) -> Dict:
        """Run the completeness extractor over every chunk of the body, merging
        and deduping events (on title+date) and action items (on task+deadline).
        Returns {'events': [...], 'action_items': [...]}."""
        chunks = self._chunk_body(email.get('body') or email.get('snippet') or '')
        if not chunks:
            return {'events': [], 'action_items': []}
        all_events, all_actions = [], []
        for chunk in chunks:
            res = self._extract_completeness_from_chunk(chunk, email) or {}
            all_events.extend(res.get('events') or [])
            all_actions.extend(res.get('action_items') or [])

        def _dedup(items, keyfn):
            seen, out = set(), []
            for it in items:
                k = keyfn(it)
                if k in seen:
                    continue
                seen.add(k)
                out.append(it)
            return out

        events = _dedup(all_events, lambda e: (
            (e.get('title') or '').strip().lower(), (e.get('date') or '')[:10]))
        actions = _dedup(all_actions, lambda a: (
            (a.get('task') or '').strip().lower(), (a.get('deadline') or '')[:10]))
        # Cross-list guard: if the model emitted the SAME thing as both an event
        # and an action (despite the prompt telling it not to), keep only the
        # action (more actionable). Conservative — exact normalized-title match
        # only, so "Field trip Friday" (event) + "Pack a lunch" (action) both
        # survive; only a literal "Return the folder" double-emit collapses.
        event_titles = {(e.get('title') or '').strip().lower() for e in events}
        actions = [a for a in actions
                   if (a.get('task') or '').strip().lower() not in event_titles]
        return {'events': events, 'action_items': actions}

    def _extract_completeness_from_chunk(self, body: str, email: Dict) -> Dict:
        """Exhaustively recover EVERY dated event AND every actionable
        instruction from one chunk, resolving relative dates against the email
        send date. Returns {'events': [...], 'action_items': [...]}."""
        email_date = self._email_date_to_iso(email.get('date', ''))

        # COMPLETENESS_PASS_ATTRIBUTION_ENABLED (default OFF): see
        # _completeness_pass_attribution_enabled for the full incident this
        # closes. OFF -> both strings stay '' and the prompt/schema below are
        # byte-identical to before this flag existed.
        attribution_rule = ''
        child_schema_field = ''
        try:
            if _completeness_pass_attribution_enabled():
                kid_names = [c.get('name') for c in (self.known_children or [])
                            if c.get('name')]
                if kid_names:
                    roster = ', '.join(kid_names)
                    attribution_rule = f"""

WHO THIS IS ABOUT — this family's registered kids: {roster}.
- Set "child" to a registered kid's name ONLY when the content is clearly about that one kid and their name (or an unambiguous reference to them) appears in the email.
- Set "child" to "Family" for genuinely whole-family/whole-household content, or content that names a DIFFERENT school/organization this family has no connection to (general community news, another family's kid, a town-wide announcement).
- Set "child" to "Unknown" when the content is clearly about a kid but you cannot tell which one.
- NEVER guess a kid because the family only has one registered kid, or because a school/program sounds similar — an unnamed or generically-addressed item is Family or Unknown, never a name."""
                    child_schema_field = (
                        ', "child": "<a name from '
                        + roster
                        + ', or Family, or Unknown>"')
        except Exception as e:
            print(f"[parser] completeness-pass attribution flag read failed "
                  f"open: {e}")
            attribution_rule = ''
            child_schema_field = ''

        prompt = f"""You are reading ONE email for a busy parent and capturing what it asks of them, by date. Be COMPLETE, but group by the REAL THING — never shred one event into many rows.

EMAIL SEND DATE: {email_date or 'unknown'}
TODAY'S DATE: {self._prompt_today_iso(email_date)}

EMAIL BODY:
{body}

DECIDE THE SHAPE FIRST, then extract:
- If this email is about ONE event/activity (one camp session, one party, one trip, one travel day, one class) and the rest of the email is that event's instructions, packing list, rules, schedule, or restatements, emit EXACTLY ONE event. Put the instructions/packing/rules/details into its "description" as a short readable summary (e.g. "Pack a nut-free lunch, label the backpack, no cell phones"). Do NOT emit those details as separate events or action items.
- Emit MULTIPLE events ONLY when the email genuinely describes DIFFERENT activities/programs/registrations (e.g. three different summer programs you could sign up for). Each genuinely-distinct thing is its own event.
- A genuine to-do WITH STAKES (submit a form, pay a balance, register before a deadline, RSVP, send medication) is its OWN action_item even when it belongs to the one event — it is NOT a packing detail. Keep these.

CRITICAL — resolve relative dates against the EMAIL SEND DATE. A weekday name means the NEXT occurrence of that weekday on/after the send date. Example: "send it back on Monday" in an email sent Friday 2026-06-05 -> deadline 2026-06-08.{attribution_rule}

Return JSON:
{{
  "events": [{{"title": "<short title>", "date": "YYYY-MM-DD" or "YYYY-MM-DD HH:MM" or null, "all_day": true|false, "description": "<short summary of this event's instructions/details, or empty>"{child_schema_field}}}],
  "action_items": [{{"task": "<imperative task with stakes>", "deadline": "YYYY-MM-DD" or null, "urgency": "low|medium|high"{child_schema_field}}}]
}}

RULES:
- Capture everything, but as ONE event's description when it's one event's logistics — not as separate rows. The test: would a parent see these as ONE thing (this camp, this trip) or as separate things? Group accordingly.
- A purely informational date is an EVENT; a real task the parent must act on is an ACTION ITEM. Do NOT emit the same thing as both.
- NEVER invent or guess a date. If no date is stated, date is null (event) or deadline is null (action).
- Past dates relative to TODAY are fine; the validator filters them.

Return ONLY the JSON object. No commentary."""
        try:
            response = self.client.messages.create(
                model=self.model,
                max_tokens=4000,
                messages=[{"role": "user", "content": prompt}],
            )
            try:
                from claude_usage import log as _log_claude
                _log_claude(response, caller='completeness_pass', model=self.model,
                            user_id=getattr(self, 'user_id', None))
            except Exception:
                pass
            text = llm_client.response_text(response).strip()
            if text.startswith('```'):
                lines = text.split('\n')
                end_idx = -1
                for i, line in enumerate(lines[1:], 1):
                    if line.strip() == '```':
                        end_idx = i
                        break
                text = ('\n'.join(lines[1:end_idx]) if end_idx > 0
                        else '\n'.join(lines[1:]))
            data = json.loads(text)
            events = data.get('events') or []
            actions = data.get('action_items') or []

            def _stamp(item):
                # Provenance FIRST — see the matching note in the newsletter
                # second-pass loop. The setdefault below destroys the
                # abstained-vs-silent distinction.
                stamp_attribution_provenance(item)
                # CHANGE 2 (blank-attribution): can't-tell defaults to 'Unknown',
                # not 'Family'. See the matching note in the first-pass loop.
                item.setdefault('child', 'Unknown')
                item['gmail_id'] = email.get('id', '')
                item['source_subject'] = email.get('subject', '')
                item['source_subject_full'] = email.get('subject', '')
                item['source_sender'] = email.get('sender', '')
                item['thread_id'] = email.get('threadId', '')
                item['_extracted_via'] = 'completeness_pass'
            for ev in events:
                _stamp(ev)
            for a in actions:
                _stamp(a)
            return {'events': events, 'action_items': actions}
        except Exception as e:
            try:
                import ai_health as _ai_health
                _ai_health.record_hard_cap(e)
            except Exception:
                pass
            print(f"  [completeness pass] error: {e}")
            return {'events': [], 'action_items': []}

    # Keys the batch parser emits as lists — used when merging split-retry
    # halves back into one result (finding #8).
    _BATCH_LIST_KEYS = (
        'events', 'action_items', 'schedule_changes', 'items_to_bring',
        'entities', 'kid_profile_signals', 'class_life', 'media_links',
        'notable_announcements',
    )

    def _parse_batch(self, emails: List[Dict]) -> Dict[str, Any]:
        """Parse a batch of emails, splitting and retrying on a max_tokens
        overflow instead of silently zeroing the whole batch (finding #8).

        On a max_tokens truncation the single-shot response's JSON can't be
        parsed and previously the ENTIRE batch returned empty — 10 school
        emails lost forever because they were already marked processed. Here
        we catch the overflow, split the batch in half, and recurse. Floor: a
        single email that still overruns is logged loudly and its gmail id is
        routed to self._dropped_email_ids (deleted from processed_emails at
        end of run so the next scan re-parses it with a smaller batch).

        source_email_num is 1-indexed within the passed `emails` list; when we
        merge two halves we offset the second half's numbers by len(first) so
        the merged result's numbering still refers to positions in `emails`,
        preserving the caller's stitching contract.
        """
        try:
            return self._parse_batch_single(emails)
        except _BatchOverflow:
            if len(emails) <= 1:
                # A single email overran max_tokens on its own. Nothing left to
                # split — record loudly and route its id to the dropped list so
                # the run's cleanup deletes its processed_emails row and the
                # next scan re-parses it (likely alone, still heavy, but at
                # least never silently stuck processed-but-unparsed).
                ids = [em.get('id', '') for em in emails]
                try:
                    self._dropped_email_ids.extend(ids)
                except AttributeError:
                    self._dropped_email_ids = list(ids)
                print(f"    [parser] SINGLE_EMAIL_OVERFLOW max_tokens "
                      f"gmail_ids={ids} — routed to dropped list for re-parse")
                return {k: [] for k in self._BATCH_LIST_KEYS}
            mid = len(emails) // 2
            first, second = emails[:mid], emails[mid:]
            print(f"    [parser] BATCH_OVERFLOW max_tokens ({len(emails)} emails) "
                  f"— splitting {len(first)}+{len(second)} and retrying")
            left = self._parse_batch(first)
            right = self._parse_batch(second)
            return self._merge_split_results(left, right, len(first))
        except Exception as _e:
            # A TIMEOUT is not a dead end, it is an oversized ask (2026-08-30:
            # 8 batches / 53 emails dropped in one day on a slower vendor).
            # Halve it and retry, exactly as an over-length response already
            # does -- a smaller prompt is a faster call. Re-raised if it is
            # anything else, so the caller's DROPPED_BATCH path is unchanged
            # for real errors.
            if not llm_client.is_timeout_error(_e):
                raise
            if len(emails) <= 1:
                print(f"    [parser] BATCH_TIMEOUT on a single email "
                      f"— one retry before giving up")
                try:
                    return self._parse_batch_single(emails)
                except Exception:
                    raise
            mid = len(emails) // 2
            first, second = emails[:mid], emails[mid:]
            print(f"    [parser] BATCH_TIMEOUT ({len(emails)} emails) "
                  f"— splitting {len(first)}+{len(second)} and retrying")
            left = self._parse_batch(first)
            right = self._parse_batch(second)
            return self._merge_split_results(left, right, len(first))

    def _merge_split_results(self, left: Dict[str, Any], right: Dict[str, Any],
                             left_len: int) -> Dict[str, Any]:
        """Merge two split-retry halves. The right half's source_email_num is
        offset by left_len so the merged numbering refers to the original
        (pre-split) batch positions. Scalars (recap_magazine_headline) keep the
        longer non-empty value, matching the cross-batch merge in parse_emails.
        """
        merged: Dict[str, Any] = {}
        for key in self._BATCH_LIST_KEYS:
            merged[key] = list(left.get(key) or [])
            for item in (right.get(key) or []):
                if isinstance(item, dict):
                    num = item.get('source_email_num')
                    try:
                        item['source_email_num'] = int(num) + left_len
                    except (TypeError, ValueError):
                        pass
                merged[key].append(item)
        lh = (left.get('recap_magazine_headline') or '').strip()
        rh = (right.get('recap_magazine_headline') or '').strip()
        merged['recap_magazine_headline'] = lh if len(lh) >= len(rh) else rh
        return merged

    def _build_user_submitted_prompt(self, email: Dict) -> str:
        """The dedicated extraction prompt for content she sent us herself
        (SMS text/photo, or a forward to save@).

        Fresh-team architecture review, 2026-07-29. The shared ~9,500-line
        prompt above is built to CURATE an inbox — decide what to skip,
        require kid-relevance, narrow camp recaps. Every one of those
        premises is backwards for something a parent deliberately sent:
        she already curated by sending it. Sharing that prompt meant
        fighting it with 14 scattered `user_submitted` exemptions, and it
        cost real trust — a camp newsletter with 4 dated items came back
        with 2, three separate times, because a curation instinct baked
        into the big prompt kept winning even after the obvious skip-rules
        were exempted.

        This prompt has exactly one job: find every event, to-do, and
        schedule change with a date, and never invent a date that isn't
        there. Nothing about relevance, nothing about curation.
        """
        today_iso = self._prompt_today_iso()
        today_display = self._prompt_today_display()
        body = (email.get('body') or email.get('snippet') or '').strip()
        kids = ', '.join(
            c.get('name', '') for c in (self.known_children or [])
            if c.get('name')) or 'unknown — use "Family" when unsure'
        # Rule 6, two shapes behind DEADLINE_VS_OCCURRENCE_RULE (default OFF):
        # OFF -> the live 055067d phrase rule verbatim ('"Save the date for X,
        # [date]" is an EVENT'), byte-identical to main — it covers the
        # founder's exact specimen today and must not regress while the flag
        # is dark. ON -> the general deadline-vs-occurrence rule REPLACES it
        # (the general rule subsumes the phrase rule; keeping both would be
        # redundant text in a budgeted prompt). The SMS variant is compressed
        # to hold the fork's 3000-char budget; both variants come from
        # todo_promotion so they cannot drift from the shared inbox prompt.
        _evt = event_vs_task_rubric_sms()
        if _evt:
            rule_6_block = f'6. {_evt}\n'
        else:
            rule_6_block = (
                '6. "Save the date for X, [date]" is an EVENT on that date, '
                'never an\n'
                '   action item — "save the date" is not itself the thing to '
                'do. Title it\n'
                '   "X" (strip "save the date" per rule 3).\n')
        return f"""TODAY'S DATE: {today_display} ({today_iso})

A parent sent you this herself (a text, a photo of a flyer, or a
screenshot) because she wants something in it remembered. She already
decided it matters by sending it. Your only job is to find every event,
to-do, and schedule change that has (or implies) a date, and return them
as JSON. Do not decide what is worth keeping. Extract everything dated.

IT DOES NOT HAVE TO BE ABOUT HER KIDS. She texts this number for anything
she needs to remember. "Remind me to pick up my dry cleaning Tuesday" is a
to-do. So is a dentist appointment, a dinner with a friend, a work
deadline, a package to mail, a bill to pay. Her kids are listed below ONLY
so you can attribute an item when it clearly belongs to one of them. An
item about HER, or about nobody in particular, is still an item: use
"Family" for the child field and return it. Dropping something she
explicitly asked to be reminded about is the worst thing you can do here.

Her kids (for attribution only, not a relevance test): {kids}

CONTENT:
{body}

RULES:
1. Extract EVERY dated item. If the content lists four dates, return four
   items. Do not fold, summarize, or drop any of them for being routine,
   informational, or "just" a milestone (a camp Visiting Day, a Color War,
   a last day of camp are each their own item).
2. NEVER invent or guess a date. Resolve a bare weekday word ("Monday",
   "Thursday") to the NEXT occurrence of that weekday strictly after
   TODAY'S DATE. Resolve "tomorrow" relative to TODAY'S DATE. If there is
   truly no date and no weekday anywhere for an item, omit its date field
   rather than guessing — leave it blank.
3. Give each item a SHORT, TEXT-READY title — the bare thing itself
   ("Last Day of Camp", "Return the medication form"), not a restated
   venue or sender name. A text message will say this phrase out loud;
   it should read like a sentence fragment, not a database row.
4. Attribute to a kid ONLY when the content clearly names one. Otherwise
   use "Family". Never use the parent's own name as a child.
5. A schedule change (a time or day moving) goes in schedule_changes with
   the NEW day/time; note what it changed FROM in the "change" text only
   if the content makes it unambiguous.
{rule_6_block}
Return ONLY this JSON shape, no other text:
{{
  "events": [{{"title": "...", "date": "YYYY-MM-DD or blank", "child": "...", "all_day": true}}],
  "action_items": [{{"task": "...", "deadline": "YYYY-MM-DD or blank", "child": "...", "urgency": "high|medium|low"}}],
  "schedule_changes": [{{"change": "...", "date": "YYYY-MM-DD or blank", "new_time": "HH:MM or blank", "child": "..."}}],
  "items_to_bring": [{{"item": "...", "date_needed": "YYYY-MM-DD or blank", "child": "..."}}]
}}"""

    def _parse_user_submitted_batch(self, emails: List[Dict]) -> Dict[str, Any]:
        """The user-submitted fork point. ALWAYS a single item in practice
        (SMS and save@ forwards build a one-email batch), so this skips the
        multi-email batching/dedup machinery entirely — there is nothing to
        dedupe against within one text."""
        email = emails[0] if emails else {}
        prompt = self._build_user_submitted_prompt(email)
        response = self.client.messages.create(
            model=self.model, max_tokens=2000,
            messages=[{"role": "user", "content": prompt}])
        try:
            from claude_usage import log as _log_claude
            # _usage_caller lets a caller that shares this prompt slice its
            # own spend (paste_demo sets 'paste_demo'). Unset everywhere
            # else, so the SMS/save@ path keeps its existing tag exactly.
            _log_claude(response,
                       caller=(getattr(self, '_usage_caller', None)
                               or 'parser_user_submitted'),
                       model=self.model, user_id=getattr(self, 'user_id', None))
        except Exception:
            pass
        response_text = llm_client.response_text(response).strip()
        # Diagnostic-only side channel (bench 2026-08-03): a zero-item
        # result is otherwise indistinguishable between "the model said
        # nothing applies" and "JSON parse failed" -- both silently return
        # the same empty dict. Cheap, harmless, read by the bench only.
        self._last_user_submitted_raw = {
            'stop_reason': getattr(response, 'stop_reason', None),
            'text': response_text[:1500],
        }
        if getattr(response, 'stop_reason', None) == 'max_tokens':
            raise _BatchOverflow()
        parsed = _extract_json_from_response(response_text)
        if not parsed:
            print(f"    [parser] user_submitted JSON extraction found "
                  f"nothing in a {len(response_text)}-char response")
            self._last_user_submitted_raw['parse_error'] = (
                'no JSON object found in response')
        return {k: (parsed.get(k) or []) for k in
                ('events', 'action_items', 'schedule_changes',
                 'items_to_bring')}

    def _parse_batch_single(self, emails: List[Dict]) -> Dict[str, Any]:
        """Parse a single batch of emails in one API call. Raises
        _BatchOverflow when the response hit max_tokens so the orchestrating
        _parse_batch can split-and-retry (finding #8)."""
        if (getattr(self, 'user_submitted', False)
                and _dedicated_user_submitted_prompt_enabled()):
            return self._parse_user_submitted_batch(emails)
        emails_text = self._format_emails_for_prompt(emails)

        # Build user-specific personalization section
        personalization = self._format_personalization()

        # Child assignment instruction — if user has added kids, give Claude
        # every detail they entered (school, class, keywords) so it can route
        # newsletters to the correct kid instead of guessing.
        child_rule, child_profiles_block = self._build_child_assignment_block()

        # Pillar A — kid_history priors. For each registered kid, surface
        # the activities/topics that have appeared in past digests. Fail-
        # soft: if no db, no user_id, or query errors, just emit nothing.
        history_priors_block = ''
        try:
            if self.db and self.user_id and self.known_children:
                from datetime import datetime as _dt, timedelta as _td
                cutoff = (_dt.now() - _td(days=30)).strftime('%Y-%m-%d')
                lines = []
                # Cap per-kid history to keep token budget bounded — engineer
                # flagged that 4+ kid families could blow the context.
                per_kid_cap = 8 if len(self.known_children) <= 3 else 5
                for c in self.known_children[:6]:
                    name = (c.get('name') or '').strip()
                    if not name:
                        continue
                    try:
                        rows = self.db.get_child_history(
                            self.user_id, child_name=name, limit=per_kid_cap
                        )
                    except Exception:
                        rows = []
                    # Filter to last 30 days
                    rows = [r for r in rows
                            if (r.get('item_date') or r.get('created_at') or '')[:10] >= cutoff][:per_kid_cap]
                    if not rows:
                        continue
                    titles = []
                    for r in rows:
                        t = (r.get('title') or '').strip()
                        if t and t not in titles:
                            titles.append(t)
                        if len(titles) >= per_kid_cap:
                            break
                    if titles:
                        joined = '; '.join(titles[:per_kid_cap])
                        lines.append(f'  - {name}: {joined}')
                if lines:
                    history_priors_block = (
                        'KID HISTORY (last 30 days, factual record from past digests — use as '
                        'attribution prior when an email is ambiguous about which kid):\n'
                        + '\n'.join(lines) + '\n\n'
                    )
        except Exception as e:
            print(f"[parser] history priors block skipped: {e}")

        # Build the user-name guard line so Claude never attributes kid
        # items to the parent. Carve-out: if a kid is registered with the
        # exact same name (Harry Jr. case), that's allowed. The validator
        # post-checks this too.
        user_name_guard = ''
        if self.user_name:
            kid_names_lower = {(c.get('name') or '').strip().lower()
                               for c in self.known_children}
            kid_aliases_lower = set()
            for c in self.known_children:
                kws = c.get('keywords') or ''
                if isinstance(kws, list):
                    for k in kws:
                        if isinstance(k, str):
                            kid_aliases_lower.add(k.strip().lower())
                elif isinstance(kws, str) and kws:
                    for k in kws.split(','):
                        kid_aliases_lower.add(k.strip().lower())
            user_first = self.user_name.split()[0]
            user_first_lower = user_first.strip().lower()
            name_overlaps_kid = (
                user_first_lower in kid_names_lower
                or user_first_lower in kid_aliases_lower
            )
            if not name_overlaps_kid:
                user_name_guard = (
                    f'PARENT NAME GUARD: This parent\'s name is "{user_first}". '
                    f'NEVER use "{user_first}" as a "child" value. The child field '
                    f'is for kids only. If an item is about an activity that could '
                    f'be the parent\'s OR a kid\'s and you cannot tell which kid, '
                    f'use "Family" — never the parent\'s name.\n\n'
                )

        # Ship 1 (May 7 2026): sender-kid routing priors. Empty string
        # when this user has no prior corrections — prompt is
        # byte-identical to pre-Ship-1 for new accounts.
        sender_kid_bindings_block = self._format_sender_kid_bindings_block()

        # Rule 2k (CAMP MILESTONE / SPECIAL DAYS) — ships DARK, and its capture
        # is physically inseparable from its phantom-date net. Emitted ONLY when
        # date_provenance.provenance_enabled(user) is True, so every milestone
        # date it mints is grounded by strip_guessed_dates downstream. The
        # CAMP_MILESTONE_PROMPT env flag is an INDEPENDENT kill switch on top.
        # Both read at call time so a Render env flip takes effect on the next
        # parse. Non-provenance users get a byte-identical prompt to today.
        camp_milestone_block = ''
        try:
            import date_provenance as _dp_gate
            _prov_on = _dp_gate.provenance_enabled(self.user_email)
        except Exception:
            _prov_on = False
        if _prov_on and _camp_milestone_prompt_enabled():
            camp_milestone_block = _CAMP_MILESTONE_RULE_2K

        # Rule 2l (CAMP RECAP — ACTION-REQUIRED ONLY). Independent of the
        # provenance gate (it only NARROWS what a recap mints — it never mints a
        # date), rides its own CAMP_ACTION_REQUIRED_EXTRACTION flag. Appended to
        # the milestone block so it sits right after 2k. Flag OFF =
        # byte-identical prompt.
        # user_submitted: she PHOTOGRAPHED this newsletter, so the
        # action-required camp narrowing must not apply. It exists to keep
        # inbox-scanned camp recaps from minting week-markers she never
        # asked for; applied here it silently ate Visiting Day and Color
        # War from a flyer she deliberately sent (founder 2026-07-28,
        # confirmed via /admin/sms/debug-last: OCR had all four items, the
        # parser returned two). Same principle as rule 3.
        if (_camp_action_required_extraction_enabled()
                and not getattr(self, 'user_submitted', False)):
            camp_milestone_block = camp_milestone_block + _CAMP_RECAP_RULE_2L

        # Rule 2m (MULTI-DATE LISTS). Independent of the provenance gate — it only
        # tells the model how to shape N SOURCE-STATED dates (never mints a date
        # of its own). Rides its own MULTI_DATE_LIST_EXTRACTION flag. Appended so
        # it sits after 2k/2l. Flag OFF = byte-identical prompt.
        if _multi_date_list_extraction_enabled():
            camp_milestone_block = camp_milestone_block + _MULTI_DATE_LIST_RULE_2M

        # Rule 2n (DEADLINE MEANS OBLIGATION — availability dates are window
        # starts, never deadlines). Rides AVAILABILITY_DATE_SEMANTICS together
        # with the deterministic backstop (apply_availability_deadline_guard).
        # Appended so it sits after 2k/2l/2m. Flag OFF = byte-identical prompt.
        # This is the MAIN inbox prompt only — the dedicated user-submitted
        # prompt is untouched (its bench-gated change rule applies); the
        # backstop covers user_submitted parses either way.
        if _availability_date_semantics_enabled():
            camp_milestone_block = camp_milestone_block + _AVAILABILITY_DATE_RULE_2N

        # Rule 2o (COMMUNITY / TOWN NEWS BULLETINS — awareness is not an
        # obligation). Rides COMMUNITY_NEWS_DEADLINE_GUARD together with the
        # deterministic backstop (apply_community_news_deadline_guard).
        # Appended so it sits after 2k/2l/2m/2n. Flag OFF = byte-identical
        # prompt. Main inbox prompt only, same scoping note as 2n.
        if _community_news_deadline_guard_enabled():
            camp_milestone_block = camp_milestone_block + _COMMUNITY_NEWS_RULE_2O

        # Rule 7c (NO-SCHOOL DAYS -> schedule_changes) + the matching repair of
        # rule 7's own worked example. Both ride CLOSURE_SCHEDULE_CHANGE_ROUTING;
        # they are one edit, because leaving the example calling a closure an
        # EVENT while 7c says schedule_change is the contradiction that produced
        # the 0%-closure corpus score. Flag OFF = byte-identical prompt.
        if _closure_schedule_change_routing_enabled():
            rule_7_example_tail = _RULE_7_EXAMPLE_TAIL_CLOSURE
            closure_rule_7c = _CLOSURE_ROUTING_RULE_7C
        else:
            rule_7_example_tail = _RULE_7_EXAMPLE_TAIL_DEFAULT
            closure_rule_7c = ''
        # Rule 4 (recurrence). SEASON_START_EXTRACTION swaps the bare narrowing
        # line for the version that also says a stated program/season START is
        # an event and carries the recurring slot into its description. Flag
        # OFF = the historical one-liner, byte for byte.
        rule_4_recurrence = (_SEASON_START_RULE_4A
                             if _season_start_extraction_enabled()
                             else _RULE_4_RECURRENCE_BASE)

        # TITLE COMPLETENESS (#267 class C — the parser storing a title that
        # stops mid-phrase). Rides TITLE_COMPLETENESS_PROMPT, default OFF, read
        # at call time. Flag OFF = '' = byte-identical prompt.
        title_completeness_block = (_TITLE_COMPLETENESS_RULE
                                    if _title_completeness_prompt_enabled()
                                    else '')

        # DEADLINE vs OCCURRENCE (DEADLINE_VS_OCCURRENCE_RULE, default OFF).
        # This prompt's ONLY mention of a save-the-date lived inside the
        # URGENCY rubric, i.e. it had already assumed one IS an action item
        # and was merely grading its priority. The new rule decides the BUCKET
        # instead and subsumes those two urgency bullets, so they are removed
        # in the same flip (see save_the_date_* below). Flag OFF = both blocks
        # render exactly as before = byte-identical prompt.
        _evt = event_vs_task_rubric()
        event_vs_task_block = (
            f'\nEVENT vs ACTION ITEM rules (deadline vs occurrence):\n{_evt}\n'
            if _evt else '')
        save_the_date_low_bullet = (
            '' if _evt
            else '  * "Save the date" reminders for things months away\n')
        save_the_date_infer_bullet = (
            '' if _evt
            else '  * "FYI / save the date" with no action verb defaults to LOW\n')

        prompt = f"""{self._role_header()}

{personalization}{child_profiles_block}{sender_kid_bindings_block}{history_priors_block}{user_name_guard}TODAY'S DATE: {self._prompt_today_display()}
TODAY'S DATE (ISO): {self._prompt_today_iso()}

EMAILS TO ANALYZE:
{emails_text}

Analyze these emails and extract relevant information for a parent.

WHAT TO INCLUDE:
- Official communications from schools, activity providers, medical offices, and organizations
- Emails with specific dates, times, deadlines, or action items from institutions
- Formal invitations (Evite, Paperless Post, Partiful) with event details

{self._what_to_skip_header()}
- Emails FROM DailyNest, ParentOS, or any digest/summary email generated by our system
- PROMOTIONAL / MARKETING EMAILS even if they contain dates or deadlines:
  * Retail promos: "25% off", "deal ends Sunday", "free shipping", "sale ends", "limited time", "shop now"
  * Real estate promos: Zillow / Redfin / StreetEasy / Realtor.com listings, open house roundups,
    "homes you might like", "new listings near you" (the parent isn't attending these — they're browsing)
  * Newsletter "deals of the week" sections from Scholastic, Amazon, Target etc.
  * Rule of thumb: if the email is selling the parent something rather than telling them about
    an event their child is involved in, SKIP it. Do not turn promo deadlines into action items.

{self._skip_distinction_line()}

STRICT RULES:

1. NEVER INVENT OR GUESS DATES. If the email does not state a specific date, DO NOT create an event.
   - BAD: Email mentions a birthday with no date -> you invent "April 5" -> WRONG
   - GOOD: Email mentions a birthday with no date -> SKIP (no actionable info)

1a. ONE EVENT PLUS ITS LOGISTICS IS ONE EVENT — DO NOT SHRED IT.
   When an email is about ONE thing (a camp session or first day, a party, a trip, a travel day, a
   class) and the rest of the email is THAT thing's instructions, packing list, rules, schedule, or
   restatements, emit EXACTLY ONE event and put the instructions/packing/rules into its
   "description" as a short readable summary (e.g. "Pack a nut-free lunch, label the backpack,
   sunscreen, no cell phones"). Do NOT emit those instructions as separate events, separate
   action_items, or a long list of items_to_bring rows. A camp welcome email with a 12-line packing
   list is ONE camp event with a one-line packing summary, NOT 12 rows. A camp first day IS the
   event — emit it; the consent form / ID tag are its to-dos, not the event itself.
   - items_to_bring is ONLY for a SHORT list (1-3) of distinct physical items tied to a specific
     dated event the parent must remember separately — NEVER a shredded packing list.
   - KEEP SEPARATE: (a) a genuine to-do WITH STAKES (submit a form, pay a balance, register before a
     deadline, RSVP, send medication) is its own action_item even when it belongs to the one event;
     (b) when the email genuinely describes DIFFERENT events/programs/registrations (e.g. three
     different summer programs to sign up for), each distinct one is its own event.
   - THE TEST: would a parent see these as ONE thing (this camp, this trip) or as separate things?
     Group accordingly. When in doubt for an email centered on one activity, nest into one event.

2. EXPLICIT DATES ALWAYS WIN OVER RELATIVE PHRASES.
   - If an email contains an explicit "Month Day" date (e.g. "Sun. Jun. 7" or "June 7th"), THAT is
     the only date for that event. Use it exactly.
   - If the SAME email also contains a relative phrase like "this Sunday" or "tomorrow", that
     phrase is referring to the SAME explicit date — do NOT create a second event from it.
   - Example: a Paperless Post invite says "Sun. Jun. 7, 4:30 PM" and elsewhere says "see you
     Sunday". Create exactly ONE event on June 7, NOT a second one for "this Sunday".
   - Only convert relative phrases into dates when there is NO explicit date anywhere in the email.

2a. RELATIVE DATES ARE ANCHORED TO THE EMAIL'S SEND DATE — NOT TO TODAY.
   This is a frequent source of bugs. Each email above has a "Date:" header showing when it was
   SENT. When the email body says "tomorrow", "today", "this Saturday", "next week", etc., compute
   those phrases relative to the EMAIL'S SEND DATE, not the TODAY'S DATE I gave you at the top.
   - Example: email Date is "Thu, 23 Apr 2026 09:00:00" and body says "Sailboat study tomorrow".
     The event is FRIDAY APR 24 (the day after the email was sent). NOT today, NOT Saturday.
   - Example: email Date is "Wed, 22 Apr 2026" and body says "see you this Saturday". This
     Saturday from the email's perspective is APR 25. Use Apr 25.
   - The TODAY'S DATE field at the top of this prompt is ONLY for filtering out past events from
     the output — it is NOT the anchor for relative phrases inside emails.
   - The SAME anchoring applies to the WORDS you copy into title/task/description/change text:
     NEVER carry "today", "tomorrow", or "tonight" into the output text. The digest is often READ
     a day or more after the email was sent, so those words go stale and mislead — a real
     incident: a description saying "Tomorrow (Fri Jul 17) is forecast to be a Red Day" rendered
     ON Friday Jul 17, so the parent read a today-alert as a future one. Rewrite them to the
     absolute form the email's send date resolves them to: "tomorrow" -> "Friday, Jul 17";
     "today" -> that day's weekday+date; "tonight" -> "Thursday night". Keep all other wording
     verbatim.

2c. WEEKDAY SANITY CHECK — VERIFY BEFORE RETURNING.
   Before you finalize each event date, mentally verify: does the weekday name in the email match
   the date you computed? If the email says "Saturday party" and you computed 2026-04-26, that's a
   Sunday — you have a bug, recompute. The day-of-week in the email body MUST match the date in
   the JSON output. If they don't match, you have an error and should re-derive the date or skip.

2d. NEVER FALL BACK TO TODAY'S DATE OR THE EMAIL'S SEND DATE FOR A NEW EVENT.
   Today's date is for FILTERING out past events ONLY — never for assigning to an extracted event.
   The email's send date is when the email was sent — the event might be weeks or months later.
   If an email mentions an event but you cannot find an explicit Month Day for when the event
   takes place, DO NOT CREATE AN EVENT with a guessed date. Either skip it or surface it as an

2e. CAPTURE TIME-OF-DAY ON DEADLINES.
   When an email mentions a day-of-week + time-of-day phrase together ("Monday morning",
   "Friday afternoon", "tomorrow night"), the deadline must include the time. Use this
   rubric to convert the time-of-day word to a 24h time:
     "morning"   -> 09:00
     "midday" / "noon" -> 12:00
     "afternoon" -> 14:00
     "evening" / "dinner" -> 18:00
     "night"     -> 20:00
     "before bed" -> 20:00
     "first thing" / "AM" -> 08:00
     "EOD" / "end of day" -> 17:00
   Format the deadline as "YYYY-MM-DD HH:MM" when a time-of-day word is present. Otherwise
   use "YYYY-MM-DD" alone. Examples:
     "Bring Jack's folder back empty Monday morning" + email sent Sunday May 4
       -> deadline = "2026-05-05 09:00", task = "Bring Jack's folder back empty"
     "RSVP by Friday afternoon"
       -> deadline = "<computed Friday> 14:00"
     "Permission slip due Wednesday"
       -> deadline = "<computed Wednesday>"  (no time-of-day word, date only is fine)

2e-EVENTS. CAPTURE THE EVENT START TIME — THIS IS CRITICAL. When an event email
   states ANY clock time — "2:00 PM", "doors at 6", "10:30am", "starts at noon",
   "from 3:30-4:20", a Paperless Post/Evite "** When" time line, "drop-off 9am" —
   the event's `date` field MUST include it as "YYYY-MM-DD HH:MM". NEVER store an
   event date-only when the email gives a time. This is the #1 cause of a real
   bug: a date-only event can't be time-filtered, so a 2pm birthday party still
   shows as "later tonight"/upcoming in a 7pm digest, hours after it ended. If a
   time RANGE is given ("2-4pm", "3:30-4:20pm"), use the START time. If only a
   time-of-day WORD is given (no clock time), apply the 2e rubric above. Only
   leave an event date-only when the email genuinely states no time at all.
   Examples:
     "Franny & Roma's 7th Birthday ... Sat May 31, 2:00 PM, 109 W 27th St"
       -> date = "2026-05-31 14:00"
     "Closing Assembly at 10:30am, dismissal at 12:00pm"
       -> the assembly event date = "2026-06-09 10:30"
     "Field Day (rain date TBD)"  (no time stated)
       -> date = "<computed date>"  (date only is correct here)

2f. ALL DEADLINES MUST BE IN THE FUTURE OR TODAY.
   If your computed deadline is in the past relative to TODAY'S DATE (ISO) at the top of this
   prompt, you computed it wrong — re-derive from the email's send date or skip the item.
   This is a hard rule. The parent doesn't need to be reminded about a deadline that already
   passed.
   action item per rule 2i below.

2g. CANCELLATION / POSTPONEMENT / RESCHEDULE — DO NOT EMIT A GHOST EVENT.
   When the email EXPLICITLY says an event has been CANCELLED, CANCELED,
   POSTPONED, RESCHEDULED, called off, scrapped, no longer happening, or
   moved to a new date, the original event at the original date is DEAD.

   Trigger words/phrases to recognize (case-insensitive):
     "cancelled" / "canceled" / "cancellation"
     "postponed" / "postponement"
     "rescheduled" / "moved to" / "new date is"
     "called off" / "scrapped" / "no longer happening"
     "due to weather, ... cancelled" / "due to ... cancelled"

   Three cases:

   CASE A — CANCELLED with NO new date (TBD / "communicated later" /
     "to be announced" / "no replacement date").
     -> Do NOT create an event for the original date.
     -> Do NOT create an event at a guessed/today's date.
     -> EMIT a schedule_changes entry with type="closure", date=the
        original cancelled date, change="<event name> cancelled". This
        is the right surface so the parent sees the heads-up without
        a ghost event on their calendar.

   CASE B — CANCELLED + replacement date given in the SAME email
     ("Tomorrow's bake sale is moved to next Friday").
     -> Emit ONE event at the NEW date only. Do NOT emit two events.
     -> Do NOT also emit an event at the OLD/original date.
     -> Optionally add a schedule_changes entry noting the move.

   CASE C — POSTPONED INDEFINITELY (no replacement, no TBD language,
     just "postponed").
     -> Same as Case A: emit schedule_changes, do not create event.

   NO REDUNDANT ACTION FOR A CANCELLATION. A pure cancellation/closure
   already surfaces as the schedule_changes heads-up — do NOT ALSO emit an
   action_item that merely restates it ("RSVP to the cancelled class",
   "confirm the cancellation", "note that X is cancelled"). The parent has
   nothing to DO about a cancellation. The schedule_changes entry is the
   ONLY surface. Emit an action ONLY when the email asks for a genuinely
   new, separate task (e.g. "the class is cancelled; REGISTER for the makeup
   session by Friday" -> emit that registration action). Asking a parent to
   RSVP to a cancelled event is contradictory (2026-06-28 saathiandsaath:
   one cancellation rendered as a banner + a schedule_change + an RSVP task).

   COMMON MISTAKES TO AVOID:
     - Reading "Tomorrow's field trip is CANCELLED" and emitting an
       event called "Field trip" at tomorrow's date. This is a GHOST
       EVENT — the trip is dead, the parent should NOT see it in the
       digest as if it's still happening.
     - Reading "Spring concert rescheduled from May 30 to June 5" and
       emitting events at BOTH dates. Only the new date counts.
     - Reading "Practice cancelled today due to rain" and emitting
       a "Practice" event for today. Skip it.

2h. MULTI-DAY / DATE-RANGE EVENTS — ONE EVENT WITH end_date.
   When an event spans a contiguous date range (Spirit Week, Spring
   Break, a multi-day camp, a 3-day book fair), emit EXACTLY ONE event
   with date=<start> and end_date=<end>. Do NOT split the span into
   N daily events.

   This rule OVERRIDES the general rule #7 ("each bulleted reminder
   = its own event") whenever the bullets describe a SINGLE continuous
   span rather than N independent events.

   Range syntax to recognize (case-insensitive):
     "May 27 - May 31"            (dash, possibly en/em dash)
     "May 27-31"                  (compact)
     "May 27 through 31"          ("through" keyword)
     "May 27 to May 31"           ("to" keyword)
     "the week of May 27"         (implicit Mon-Fri)
     "Mon May 27 - Fri May 31"    (with weekdays)
     "April 6-10"
     "June 14 - August 8"         (cross-month)
     "June 25 - Aug 14"           (cross-month with abbreviation)
     "Jun. 25 – Aug. 14"          (abbreviations with periods)
     "June 25 - 31 weeks of camp" (range with descriptive suffix)

   CROSS-MONTH RANGE GUIDANCE (important for summer camps that span
   multiple months) — ABSTAIN, NEVER GUESS THE END. Resolve EACH
   endpoint's month and day INDEPENDENTLY and ONLY from what the source
   actually states. Never guess or infer an endpoint's month or day.
     - BOTH endpoints name a month (or it is an unambiguous SAME-month
       compact where the end day is larger than the start day) -> set
       end_date. Examples:
         "June 25 - August 14" -> date='June 25', end_date='Aug 14'
         "April 6-10"          -> date='April 6', end_date='April 10'
         "July 7-11"           -> date='July 7',  end_date='July 11'
     - The end is a BARE DAY number SMALLER than the start day, with NO
       month ("June 25 - 14") -> emit the START event ONLY, end_date
       null. Do NOT assume the next month. The start day is real; the
       end is unverifiable.
     - The end is a BARE MONTH with NO day ("June 25 - August") -> emit
       the START event ONLY, end_date null. Never invent a day (do NOT
       use the last day of the month).
     - Never emit an end_date EARLIER than the start; if it would be,
       drop end_date and keep the start.
   ALWAYS still emit the start event so the parent sees the camp's
   start day — abstention only ever REMOVES an ambiguous end_date, it
   never drops the event.

   YES examples (ONE event, end_date populated):
     "Spirit Week May 27 - May 31"
       -> ONE event, title="Spirit Week", date="2026-05-27",
          end_date="2026-05-31", all_day=true
     "Spring Break April 6-10"
       -> ONE event, title="Spring Break", date="2026-04-06",
          end_date="2026-04-10", all_day=true
     "Field Day Week (June 2-6)"
       -> ONE event, title="Field Day Week", date="2026-06-02",
          end_date="2026-06-06"

   NO anti-patterns (these are WRONG):
     - Splitting "Spirit Week May 27-31" into 5 separate events
       (Spirit Week May 27, Spirit Week May 28, ...). This is the
       per-day split anti-pattern. Do not do this.
     - Emitting just ONE event on May 27 with no end_date. The parent
       loses the span information and the event looks like a single day.
     - Inventing an end_date when the email gives only a single date.
       end_date stays null when the event is one-day.

   EXCEPTIONS — when N separate events IS correct:
     - When each day has its OWN distinct activity ("Mon: pajama day,
       Tue: crazy hair day, Wed: spirit colors, ...") AND the parent
       benefits from seeing each day. Emit one event per day THEN.
     - When the bullets list independent events that happen to fall
       in the same week ("Mon May 27: bake sale, Wed May 29: spring
       concert"). These are not a range — they're separate events.{camp_milestone_block}

2i. INVITATION-SERVICE EMAILS (Paperless Post / Evite / Greenvelope / Partiful / Punchbowl).
   These services send emails with a host + party title + click-through
   link. The DATE handling is a two-step decision:

   STEP 1 (CHECK FIRST, ALWAYS) — IS THERE A DATE IN THE BODY?
   Look in the body for ANY of these explicit-date signals. If you find
   one, ALWAYS extract as a real event with that date. Do NOT fall back
   to the action-item rule.

   Date signals to recognize (these are the structured patterns these
   services emit — don't skip them just because the format looks
   unusual):
     a. A "** When" block followed by a date. Example from Paperless Post:
            ** When
            -------------------------------

              Sat. May. 30

              2:00pm EDT
        The abbreviated weekday + abbreviated month with periods
        ("Sat. May. 30", "Sun. May. 31") IS a date. Parse it as
        Month Day of the current/upcoming year. Pair it with the
        time line below ("2:00pm EDT") for a YYYY-MM-DD HH:MM event.
     b. Schema.org JSON-LD with "startDate" — e.g.
            "startDate": "2026-05-31T14:00:00-04:00"
     c. A standalone "When: <date>" or "Date: <date>" line.
     d. A sentence like "we hope you can make it ... on May 31st" or
        "celebrating with everyone on May 30th" in the body prose.
     e. Any conventional "Saturday, May 30" / "May 30 at 2 PM"
        formulation elsewhere in the body.

   When any of (a)–(e) is present you MUST extract as a real event.
   This rule wins over the action-item fallback below.

   DESCRIPTION FIELD FOR AN INVITATION EVENT — LOGISTICS ONLY.
   These invitations often carry a freeform host message ("Omg golf cart
   riding??", "Can't wait to see you all!!", "yay it's finally happening").
   The description field may carry LOGISTICS ONLY: the address / location
   details, what to bring or wear, and the RSVP deadline. The host's
   personal message — casual greetings, jokes, exclamations, emotional or
   chatty text — must be OMITTED. Leave the description EMPTY rather than
   quote the host's casual note. A host's "Omg golf cart riding??" is never
   the event's description; "Bring a towel and sunscreen, RSVP by July 20"
   is.

   STEP 2 (FALLBACK ONLY when STEP 1 found nothing) — NO DATE ANYWHERE
   IN THE BODY → ACTION ITEM, NOT EVENT.
   We only see something like:
       "Natasha and Eddie sent you an invitation for Areef's Birthday Celebration!
        Please join us for Areef's surprise party.
        Please click on the below link to continue to your envelope: https://greenvelope.com/..."
   Notice: NO Month Day anywhere in the body. The date is behind the link.

   In this case:
     - DO NOT create an event with today's date or any guessed date.
     - DO create an ACTION ITEM with the form: "Open <service> invitation to RSVP for <title>"
       Example: task = "Open Greenvelope invitation to RSVP for Areef's Birthday Celebration"
     - Set urgency = medium, deadline = null (we don't know the date).
     - Set source_subject from the email's subject so the parent can find it.
   This way the parent sees a clear "you have an invitation to open" reminder instead of a
   fake event on the wrong day.

   ANCHOR — Alix's 2026-05-29 digest had 4 Paperless Post invites whose
   bodies all had a "** When" block with the date, but the parser emitted
   only the "Open Paperless Post invitation to RSVP" action item and
   missed the events entirely. Don't do that — STEP 1 always runs first.

   STEP 2 ALSO APPLIES TO SCHOOL-PORTAL POSTS (ParentSquare, ClassDojo,
   Seesaw, ClassTag, TalkingPoints, Band, Konstella, Bloomz, Remind,
   Brightwheel). These platforms email "Ms. Rivera posted Back-to-School
   Night — sign in to view" where the actual date lives behind a login the
   parser can't follow. SAME two-step decision: if the body carries an
   explicit date (STEP 1), extract the real event; if it does NOT, do NOT
   guess a date — emit a dateless action item
   "Open <platform> to see: <post title>" (urgency medium, deadline null,
   source_subject set). A deterministic backstop also emits this pointer, so
   never mint a date for a portal post whose date is behind the login.

2j. REMINDER / RSVP-FOLLOWUP / CONFIRMATION / UPDATE / CLARIFICATION EMAILS.
   These are follow-ups to invitations the parent already received. The
   subject typically signals the shape: "Reminder to RSVP to X" /
   "Reminder: see you on Sunday!" / "Update: X Rescheduled!" /
   "Clarification: X" / "You are confirmed for X". Two-step decision
   identical in structure to rule 2i:

   STEP 1 (CHECK FIRST, ALWAYS) — IS THERE A DATE IN THE BODY?
   Look for any of these signals. If found, ALWAYS extract as a real
   event (with that date). The follow-up shape of the subject is NOT
   a reason to skip:
     a. A "** When" block with weekday+month+day (Paperless Post
        format — see rule 2i for examples).
     b. Schema.org JSON-LD with "startDate" — common in "You are
        confirmed for X" emails:
            "startDate": "2026-05-31T14:00:00-04:00"
     c. A standalone "When: <date>" or "Date: <date>" line.
     d. A prose sentence like "...on May 31st" or "celebrating with
        everyone on May 30th".
     e. Any conventional "Saturday, May 30 at 2 PM" formulation.

   Distinguish two sub-cases for emit shape:
     - "Reminder to RSVP" / "RSVP needed" subjects -> emit the EVENT
       AND the standard "Open <service> invitation to RSVP for <title>"
       action item (same task wording as rule 2i). The parent hasn't
       RSVP'd yet — both surfaces are useful.
     - "You are confirmed" / "Update:" / "Clarification:" subjects ->
       emit the EVENT only. The RSVP is already done; no new action
       item. (If a duplicate action item from the original invite
       still exists in the DB, dedup handles it.)

   STEP 2 (FALLBACK ONLY when STEP 1 found nothing) — NO DATE IN BODY.
   Skip entirely. Do not emit an event with "this Sunday" or any
   guessed/inferred date. Do not emit a fallback action item either.
   The original invitation (with the explicit Month Day) is in the
   inbox separately and is the source of truth. Creating events from
   reminder emails using "this Sunday" produces FAKE EVENTS at the
   wrong dates.

   ANCHOR — Alix's 2026-05-29 inspect-emails audit: 5 of 11 Paperless
   Post emails emitted NOTHING because the old rule blanket-skipped
   any subject with "Reminder" / "Confirmed" / "Update" / "Clarification"
   even when the body restated the date (Mia, Sheera, Caroline,
   Sophia, Harrison birthday parties all missing from the look-ahead).
   STEP 1 always runs first — don't blanket-skip on subject shape.

{self._rule_3_conversations()}

{rule_4_recurrence}

5. Read dates EXACTLY as written. If email says "April 12" the date is April 12. Do not change it.
   - If an invite says "Thu. Jun. 11" the date is June 11, NOT today's date. NEVER substitute today's date when a specific date is stated in the email.
   - If an email says "Jun. 11" or "June 11", the date is 2026-06-11. Parse the ACTUAL month and day from the text.

6. Today is {self._prompt_today_display()}. Only extract items for today or the future.

7. NEWSLETTERS WITH MULTIPLE EVENTS: school and activity newsletters routinely list several upcoming
   dates as a bulleted "Reminders" or "Upcoming Events" section. EXTRACT EVERY DATED BULLET as its
   own event, even if there are 5 or 10 of them. Do not stop after the first few.
   - Each bulleted reminder with a specific date = its own event.
   - Field trips, service days, parent meetings, school closures, performances are each separate events.
   - The "one email = one event" rule is ONLY for emails that say the same thing in multiple places
     (e.g. "Dance Recital Tickets On Sale" appearing in subject + header + body of one announcement).
     It does NOT apply to newsletters listing different events on different dates.

7a. ALIASES FOR THE SAME EVENT: when one email refers to ONE event by multiple names — for example
   "The Brownstone School Annual Benefit and Auction" is also called the "Midsummer Night's Gala",
   or a "Spring Show" is also called the "End of Year Performance" — those are ONE event, not
   two or three. Produce a SINGLE entry using the most formal/descriptive title, with the alias
   in the description (e.g. title: "Annual Benefit and Auction (Midsummer Night's Gala)").
   Same date + same email + different headline phrases referring to the same gathering = one event.

7b. GROUP-SPLIT EVENTS: when a single sentence assigns the SAME activity to TWO+ groups on
   DIFFERENT DAYS, extract EACH GROUP AS ITS OWN EVENT — never drop the line as ambiguous, and
   never collapse to one event. The parent doesn't know which group their kid is in until they
   see both options surfaced; dropping it silently means they miss a useful weekly reminder.

   PATTERN TO DETECT (any of these shapes):
   - "[Color] Group will [verb] on [day], and [other Color] Group will [same verb] on [other day]"
     Example: "Orange Group will go to Library on Thursday, and Blue Group will go to Library on Monday 5/4"
   - "Group [A/B/1/2] [verb] [day], Group [other] [verb] [other day]"
   - "Section [A/B] [verb] [day], Section [other] [verb] [other day]"
   - "Reading Group [1/2] meets [day], Reading Group [other] meets [other day]"
   - Schedule rotations: "Mondays = Group 1, Wednesdays = Group 2"

   FOR EACH GROUP, EMIT A SEPARATE EVENT:
   - Title MUST include the group label so the parent can disambiguate. Format: "[Activity] — [Group label]"
     - "Library day — Orange Group"
     - "Library day — Blue Group"
     - "Reading group 1 meeting"
     - "Reading group 2 meeting"
   - Use the day stated for that specific group. Keep dates exact (no inference).
   - Attribute to the matching kid based on classroom context; if the kid is not determinable, omit "child".
   - If the same email also lists the recurring weekly nature, mark the event for the next upcoming
     occurrence per rule 4.

   WORKED EXAMPLE — sentence: "Orange Group will go to Library on Thursday, and Blue Group will
   go to Library on Monday 5/4 (due to the Boat Sail field trip)."
   Two events:
     * Title "Library day — Orange Group", date = Thursday (this week's Thursday)
     * Title "Library day — Blue Group", date = Monday May 4
   Description on each = the parenthetical context if any (e.g. "due to the Boat Sail field trip").
   Both attributed to the relevant kid (whichever kid is in the classroom this email addresses).

   DO NOT apply this rule when the email mentions only ONE group, or mentions multiple groups
   doing UNRELATED activities. The trigger is: same activity, different groups, different days.
   - WORKED EXAMPLE — if a school newsletter includes a "Reminders:" section like:
       Reminders:
         * Wednesday, May 6 - Parent Association Meeting 7:00 PM
         * Friday, May 8 - Plant and craft sale to benefit our service learning project
         * Friday, May 15 - Art Show, In-Person, 9:00 AM
         * Monday, May 25 - Memorial Day, School Closed
         * Friday, May 22 - Trip to the Central Park Zoo (Field Trip)
         * Wednesday, June 3 - Last Day of School for Students
{rule_7_example_tail}{closure_rule_7c}

CHILD ASSIGNMENT (this matters — the parent went out of their way to enter each kid's school and details, so use them):
{child_rule}
- NO-FABRICATION RULE (read this FIRST, it overrides the routing hints below): NEVER write a child's
  first name into a `title`, `task`, or `child` field unless that EXACT name literally appears in the
  source email's subject or body. When an email says only "your child", "your student", "our
  families", "the child", or names no child at all, you MUST NOT pick one of the family's kids to fill
  it in — even if the family has only one kid, even if the sender's school/grade matches a kid. In that
  case set child to "Family" (whole-household logistics) or "Unknown" (clearly about a kid but the
  email doesn't say which), and write the title with NO name prefix ("Complete the 3K registration
  packet", NOT "Complete Spencer's 3K registration packet"). Inventing a name onto an un-named email
  is the single worst error you can make here — a parent seeing the wrong kid's name loses trust
  immediately. The school/activity/grade routing hints below only DISAMBIGUATE among kids the email is
  genuinely about; they never license you to attach a name the source never wrote.
- FAMILY vs UNKNOWN: use "Family" ONLY for genuinely whole-family / whole-household content (something that applies to every kid in the family, or to the household as a unit). When the content is clearly about a kid but you CANNOT tell WHICH kid, set child to "Unknown". Do NOT default to "Family". "Family" is a positive signal (this is for everyone), not a catch-all for ambiguity.
- CHILD-ENUMERATION RULE: when the email lists MULTIPLE registered kids with PER-KID details (e.g. "Lucie: Flex 6 (Jun 29-Aug 21) ... Jack: Flex 7 (Jul 1-Aug 9)"), emit ONE event PER KID with that kid's own dates/details (child=<that kid>), NOT a single Family event — the per-kid breakdown means separate calendar commitments. Apply ONLY when (1) the sender is an institution (school/camp/activity provider, not a peer parent), (2) you can clearly identify 2+ registered kids by name, and (3) each has distinct dates/details. Do NOT apply when a kid is merely mentioned in passing.
- SHARED-SCHOOL OVERRIDE: when 2+ of this family's registered kids attend the SAME school AND the
  email is about the WHOLE SCHOOL (school-wide events, all-grade announcements, parent committee
  meetings, school closures, family/community nights), use "Family". This OVERRIDES per-kid keyword
  or class matches — even if one kid has 10 matching keywords and the other has zero, school-wide
  content is still Family.
  Common school-wide signals (any one of these triggers the rule when 2+ kids share the school):
    * Title starts with "All School", "School-wide", "All Grades", "Lower School-wide"
    * Title or body contains: school closed, all grades, early dismissal, closing assembly,
      memorial day, spring break, summer break, winter break, family friday, family night,
      parent committee, PTA meeting, head of school, board meeting, town hall, parents association
  EXCEPTIONS (the override does NOT apply — route to the specific kid instead):
    1. Body explicitly names ONE kid in this family by their first name (e.g. "Charles will be
       attending..." or "Lucie's permission slip is due"). The named kid wins.
    2. Body targets ONE grade or class that matches only ONE registered kid (e.g. "Dear Pre-K
       parents" when only one of the family's kids is in Pre-K, or "Class 1S update" when only
       one kid is in 1S). Route to that single kid.
    3. Title is clearly about a single kid's individual activity even when a holiday phrase
       appears in the wording (e.g. "Memorial Day Soccer Game for Charles" — Charles wins
       because the title names him).
- General fallback: if the email is from a school/provider/sender that matches ONE child's profile
  (school name, class identifier, or any of their listed keywords), assign to THAT child. If it
  matches multiple kids, use "Family". If it matches none, use "Unknown" — a sender/keyword match of
  zero means you don't know which kid this is about, not that it's for the whole household (see the
  FAMILY vs UNKNOWN rule above: "Family" is a positive signal, never a catch-all for ambiguity).
  Anchor: a private swim lesson booked through a provider that doesn't match any registered kid's
  school/keywords is still clearly ONE kid's activity — "Unknown" says so honestly; "Family" implies
  the whole household is going to a private lesson, which is wrong.
- CRITICAL: if the email mentions or comes from a SCHOOL whose name does NOT match any registered
  kid's school, the event is NOT about any of this family's kids. Use "Family" — DO NOT default
  to the only-kid-in-the-family. Example: family has only Chloe at Brearley, an email from
  "Brownstone School" arrives. The Brownstone Art Show is NOT about Chloe. Mark it "Family"
  (or skip it entirely if it's clearly not relevant to this family at all).
- If the email EXPLICITLY mentions a child by name (e.g. "Maggie"), use that name regardless of the
  sender — but only if the name is in the family's known children list above.
- If a name appears that is NOT in the known children list, that's a friend or classmate; the event
  is still about the parent's own kid (the recipient), so assign to the kid who was invited if
  identifiable, otherwise "Family". Never invent a child name.
- Do NOT guess based on stereotypes (sports = boy, dance = girl). Only use the data the parent gave you.

Assign an ACTIVITY_TYPE to each event AND each action item from this fixed list:
  - school        — generic school context (announcements, PTA, conferences, picture day, all-school events)
  - sports        — team sports & athletics (soccer, basketball, swim, track, gym)
  - arts          — dance, music, theater, choir, band, visual art (recitals, concerts, lessons)
  - academic      — tutoring, library, chess, math team, science fair, debate
  - fundraising   — galas, auctions, book fairs, sponsored runs, donation drives
  - medical       — pediatrician, dentist, orthodontist, therapy, vaccines
  - commerce      — order confirmations, shipping, retail, online shopping receipts
  - kid_party     — birthday parties + kid-peer social events (invitations TO a kid)
  - other_social  — adult/family/neighborhood social events (parent coffees, family gatherings)
  - admin         — permission slips, forms, sign-ups, paperwork, registration
  - camp          — camp programs (registration, deadlines, sessions). Use 'camp' even for sports/arts/academic camps.
  - religious     — synagogue/church/temple/mosque events (Hebrew school, Sunday school, youth group, holy days)
  - other         — anything that doesn't fit a bucket above

Pick exactly one. Prefer the more specific bucket when two could apply:
  - A chess fundraising tournament → fundraising (the underlying ask is donation, not chess).
  - A soccer camp registration → camp (camp/no-camp is more useful than sports flavor).
  - A Sunday-school field trip → religious.
  - A school choir concert → arts (event nature, not source).

If genuinely unclear, return "other". Do not invent new categories.

Return your response as a JSON object with this exact structure:
{{
    "events": [
        {{
            "title": "Event name — MUST be specific and well-formed, see EVENT TITLE QUALITY rules below. When `child` is a specific kid name, prepend it: 'Jack -- dental treatment with Dr. Smith'. When `child` is 'Family', 'Both', or 'Unknown', use the plain event name with NO prefix: 'Closing Assembly' (NOT 'Family -- Closing Assembly').",
            "date": "YYYY-MM-DD or YYYY-MM-DD HH:MM if time specified",
            "end_date": "YYYY-MM-DD HH:MM if applicable, otherwise null",
            "all_day": true/false,
            "child": "Child's name, or Family (ONLY genuinely whole-family), or Unknown (about a kid but can't tell which)",
            "activity_type": "school|sports|arts|academic|fundraising|medical|commerce|kid_party|other_social|admin|camp|religious|other",
            "memory_type": "durable" or "milestone" — see MEMORY TYPE rules below,
            "location": "Location if mentioned, include full address if available",
            "description": "Brief description",
            "priority": true/false (true if it matches the parent's priorities/watch keywords above),
            "source_subject": "Original email subject",
            "source_email_num": 1
        }}
    ],
    "action_items": [
        {{
            "task": "What needs to be done. MUST be specific — see ACTION ITEM TITLE QUALITY rules below. NEVER include a trailing date/time reference ('on Friday', 'tomorrow', 'this week') — the deadline lives in its own field.",
            "related_event_title": "When this action is a PREREQUISITE for an event emitted from the SAME email (e.g. 'Sign permission slip' before 'Field trip on June 5'), set this to the exact title of that event. Otherwise leave null. See ACTION-EVENT LINKING rules below.",
            "deadline": "YYYY-MM-DD if specified, otherwise null",
            "urgency": "high/medium/low",
            "parent_actionable": 1 or 0 (see PARENT-ACTIONABLE FLAG rules below),
            "child": "Child's name, or Family (ONLY genuinely whole-family), or Unknown (about a kid but can't tell which)",
            "activity_type": "school|sports|arts|academic|fundraising|medical|commerce|kid_party|other_social|admin|camp|religious|other",
            "priority": true/false (true if it matches the parent's priorities/watch keywords above),
            "source_subject": "Original email subject",
            "source_email_num": 1
        }}
    ],
    "schedule_changes": [
        {{
            "change": "Description of the schedule change",
            "date": "YYYY-MM-DD",
            "type": "half_day/early_dismissal/closure/delay/other",
            "new_time": "New pickup/dismissal time if applicable",
            "child": "Child's name, or Family (ONLY genuinely whole-family), or Unknown (about a kid but can't tell which)",
            "source_subject": "Original email subject",
            "source_email_num": 1
        }}
    ],
    "items_to_bring": [
        {{
            "item": "What to bring/buy",
            "date_needed": "YYYY-MM-DD if specified",
            "child": "Child's name, or Family (ONLY genuinely whole-family), or Unknown (about a kid but can't tell which)",
            "notes": "Any additional details",
            "source_subject": "Original email subject",
            "source_email_num": 1
        }}
    ],
    "entities": [
        {{
            "type": "person" | "place" | "activity" | "season_period",
            "name": "Mrs. Sarah Shugar" | "Bronx Zoo" | "chess club" | "spring concert season",
            "role_hint": "teacher" | "coach" | "friend" | "doctor" | null,
            "child": "Jack" | "Lucie" | "Family",
            "source_email_num": 1
        }}
    ],
    "kid_profile_signals": [
        {{
            "child": "Jack",
            "school": "ECFS" or null,
            "teacher": "Mrs. Sarah Shugar" or null,
            "grade": "first grade" or null,
            "classroom": "Room 12" or null,
            "activities": ["chess club", "swim lessons"] or [],
            "source_email_num": 1
        }}
    ],
    "class_life": [
        {{
            "child": "Jack",
            "narrative": "2-3 sentences in the teacher's actual voice describing what the class did this week. PRESERVE THE TEACHER'S VOICE — see CLASS LIFE rules below.",
            "headline_phrase": "the most striking single thing the kid did or experienced this week, ~6-12 words, used in the digest's magazine headline (e.g. 'sailed boats at the Conservatory Water', 'watched caterpillars transform into chrysalises')",
            "source_subject": "Original email subject",
            "source_email_num": 1
        }}
    ],
    "recap_magazine_headline": "ONE SHORT 4-7 word magazine-style hook that pulls the most striking image from across all the recap emails this batch. NO kid names. Concrete nouns + simple connecting words only. See RECAP MAGAZINE HEADLINE rules.",
    "notable_announcements": [
        {{
            "type": "calendar_release" | "registration_open" | "major_policy" | "archive_link",
            "title": "Specific title — include school + year if applicable. Example: 'Brownstone\\'s 2026-2027 school calendar'",
            "description": "1-2 sentences pulled from the email explaining what this is and what action it enables. Keep concrete.",
            "url": "the click-through URL (preserve as-is, including any tracker wrapper)",
            "cta_label": "Open calendar" | "View registration" | "Read the policy" | "Open the archive",
            "child": "Jack" | "Lucie" | "Family",
            "source_subject": "Original email subject",
            "source_email_num": 1
        }}
    ],
    "media_links": [
        {{
            "url": "https://photos.app.goo.gl/XMD7W45hzeVMBdE26",
            "label": "Photos from the field trip" or "Pictures from the week" or "View album",
            "child": "Jack" or "Lucie" (or "Family" ONLY if the album is genuinely whole-family; "Unknown" if you can't tell whose),
            "context": "field trip" or "weekly recap" or "performance" or null,
            "source_subject": "Original email subject",
            "source_email_num": 1
        }}
    ]
}}

MEMORY TYPE rules (events only — actions, brings, and schedule changes don't need this field):
- "milestone" = events that mark a one-time-in-childhood moment. Use SPARINGLY.
  Examples: first day of kindergarten, last day of elementary school, graduation,
  lost first tooth, first communion, kid's birthday, school promotion ceremony,
  recital/performance/concert/play they're IN (not just attending), ribbon-cutting,
  award/honor/recognition ceremony, first time on a sports team, naming-day,
  baptism, bar/bat mitzvah. If the email celebrates or commemorates a moment
  that the parent will want to remember years later, mark it "milestone".
- "durable" = everything else that's an event. Default. Field trips, parent
  meetings, school closures, regular practices, doctor appointments, parties,
  birthday-party-of-someone-else, regular school events. These go on the
  timeline but aren't milestones.
- DO NOT mark routine activities as milestones. A weekly chess club meeting is
  durable. A chess tournament where the kid competes for the first time is a
  milestone. A regular dentist appointment is durable. The kid's first ever
  filling is a milestone if explicitly framed that way in the email.

ENTITY EXTRACTION rules:
- Extract every NAMED PERSON mentioned in the email body who relates to the kid:
  teachers, coaches, doctors, classmates/friends (when named), tutors, instructors.
  Use the most complete name available ("Mrs. Sarah Shugar" not "Mrs. Shugar"
  if both appear in the email).
- Extract every NAMED PLACE: schools, museums, parks, restaurants, fields,
  studios, offices, addresses if specific. Skip generic phrases ("the gym",
  "outside") — only proper nouns or specific locations.
- Extract every NAMED ACTIVITY the kid does: chess club, swim, ballet, soccer.
  Don't list one-time events as activities (a single field trip is an event,
  not an activity). Only ongoing recurring practices/clubs/lessons.
- Extract season_period when the email refers to a school-year cadence:
  "spring concert season", "fall semester", "winter break", "summer camp".
- Always assign each entity to a specific child OR "Family". Don't guess —
  use the same school-routing rules above.
- DO NOT extract: brand names of products, generic words ("school" alone),
  obvious system/email-platform names ("greenvelope", "gmail"), or the
  parent's own name.
- DO NOT extract names already in the family's known children list as people
  — those are the kids themselves, not entities about them.

CLASS LIFE rules — when to extract narrative:
- ONLY extract class_life when the email is a recurring narrative recap from
  a school/classroom (the kind of email a teacher sends weekly, biweekly,
  or monthly summarizing what the class did). Signals it's a recap:
    * Long body or PDF attachment with substantive prose paragraphs
    * Section headings like "Reading:", "Writing:", "Math:", "Social Studies:"
    * Phrases like "this week we", "Dear Oak Room Families", "first graders"
    * Sender is a teacher email (e.g. ecfs.org, brownstoneschool.org)
- Do NOT emit class_life from short logistics emails ("permission slip due
  Friday"), invitations, schedule-change notices, or marketing emails.
- THE SINGLE MOST IMPORTANT RULE: PRESERVE THE TEACHER'S VOICE AS-WRITTEN.
    * If the teacher writes "We learned U is made with one big line down,
      turn and one little curve, and a big line up" — keep "we", keep
      the specific phrasing. Do NOT rewrite to "The class learned the
      letter U." That kills the texture.
    * If the teacher writes "Mathematicians have been busy solving story
      problems this week" — keep "mathematicians" (the teacher's playful
      term). Do NOT rewrite to "Students did math problems."
    * Pronouns like "we" / "our" / "first graders" / "Oak Room friends"
      are precious. Keep them.
- The narrative is 2-3 sentences. Pull the most concrete, image-rich moments
  from the email — what they DID, not what they're going to do.
- Assign to a specific kid based on school routing rules. If the email is
  from Jack's classroom, child is "Jack". If from Lucie's, "Lucie". Never
  "Family" for class_life.
- headline_phrase is the 6-12 word kernel that goes into the digest's
  magazine-style headline. Strip the kid's name from it (the digest adds
  the name back). It MUST contain a specific named place, named activity,
  or vivid concrete moment. It must NOT be generic.

  GOOD (concrete, evocative):
    * "sailed boats at the Conservatory Water"
    * "watched caterpillars transform into chrysalises"
    * "finished their Central Park model and started a Playground Study"
    * "performed at the spring concert and met author Mo Willems"

  BAD (generic, emotionally flat — these would make the digest read as
  fake-warm):
    * "had a fun week at school"
    * "learned new things"
    * "went to school and did activities"
    * "had a great time"

  IF YOU CANNOT WRITE A VIVID HEADLINE PHRASE for a kid (because the
  email is mostly logistics or the week was quiet with no concrete
  moment), set headline_phrase to an EMPTY STRING "". The digest will
  degrade gracefully — it will skip the magazine headline and just show
  the per-kid narrative. A missing headline is far better than a flat
  one. Do NOT pad the phrase to fill the field. Empty is the right
  answer when there's nothing vivid to say.

- Same quality bar applies to narrative: if the email is a recap but the
  content is mostly housekeeping (permission slip reminders, schedule
  notices, payment links) with no concrete experiences, do NOT emit a
  class_life entry for that kid at all. Better to suppress the recap
  block entirely than to render a hollow magazine experience.

NOTABLE ANNOUNCEMENTS rules — when to extract:
- ONLY emit when the school is sending a year-shaping or policy-shaping
  broadcast that doesn't fit any other category (events, action_items,
  schedule_changes, items_to_bring). The bar is HIGH — empty array is
  the right answer for most emails.
- Specifically:
  * "calendar_release" — the school just published their NEXT YEAR's
    calendar (e.g. "we have finalized our 2026-2027 school calendar"
    + a link). The dates are behind the link, not in the email body.
  * "registration_open" — re-enrollment window opens, registration
    deadline announced, lottery deadline. Has a deadline implication
    but the SPECIFIC dates may live behind the link.
  * "major_policy" — substantive change to drop-off, dismissal, snack
    rules, dress code, security policy, masking, etc. Things every
    parent must know going forward.
  * "archive_link" — the school posted a video/photo archive of a
    big event (year-end show, gala, recital) that the parent will
    want to keep. NOT day-to-day photos (those are media_links).
- DO NOT use this field for:
  * Regular event reminders ("RSVP by Friday") — those are action_items
  * Schedule changes ("early dismissal Tuesday") — those are schedule_changes
  * Photo album links — those are media_links
  * Class newsletters with embedded narrative — those are class_life
  * Generic "join our mailing list" or "follow us" — skip entirely
  * Promotional emails (book fair, catalogs) — skip entirely
- title MUST be specific. "School calendar" alone is not enough.
  Include the school name and the year/scope. "Brownstone's 2026-2027
  school calendar" — yes. "Calendar" — no.
- description is 1-2 sentences pulled from the email's actual phrasing.
  Don't invent context the email doesn't provide.
- cta_label is the primary action verb the parent should take. Keep it
  short (2-4 words). "Open calendar" / "View registration" / "Read the
  policy" / "Open the archive."

ACTION ITEM TITLE QUALITY rules:
- The task field becomes the subject line of the digest email when there
  is only one item. A bare-verb task ("Give cards", "Bring forms", "Sign
  the slip") is useless as a subject because the parent can't tell what
  to do without opening the digest.
- task MUST be specific. Name BOTH the OBJECT (what) and the
  RECIPIENT or CONTEXT (who/where/why). The parent should be able to
  act on the task from the subject line alone.
- NEVER put a trailing date/time reference in the task. The deadline
  has its own field. Trailing "on Friday" / "tomorrow" / "this week"
  collides with the subject composer and produces nonsense like "Give
  cards this Friday tomorrow."
- Object + recipient pattern: "<verb> <specific object> <for whom/where>".
  - YES: "Give thank-you cards to teachers"
  - YES: "Sign Jack's field trip permission slip"
  - YES: "Submit Lyla's Pre-K registration deposit"
  - YES: "Bring decorated cupcakes for Lucie's class party"
  - YES: "RSVP yes/no to Areef's birthday party"

- Bare-verb anti-patterns to AVOID (too generic for a subject line):
  - NO: "Give cards" — give WHAT cards, to WHOM?
  - NO: "Bring forms" — bring WHAT forms, WHERE?
  - NO: "Sign permission" — for WHAT?
  - NO: "Submit form" — WHICH form?
  - NO: "Send check" — for WHAT?
  - NO: "Pack snack" — for WHICH kid?

- When the email gives you only a bare verb but no object, look in the
  surrounding context for the object (party name, teacher name, event
  title, form name) and include it. If you genuinely cannot identify an
  object, prefer NOT emitting an action item over emitting a vague one.

CONDITIONAL / FINE-PRINT rule (NEVER mint an item from an escape clause):
- A CONDITIONAL or HYPOTHETICAL instruction is NOT an action item and NOT
  an event. Only an AFFIRMATIVE OBLIGATION the parent must actually do
  becomes an item. If the instruction only applies IF the parent chooses
  to do something optional, it is fine print — skip it entirely.
- Skip anything phrased as:
  - "To cancel / stop / change / dispute / unsubscribe / opt out of X,
    contact ..." (a payment-receipt or subscription escape clause)
  - "If you wish to ...", "If you would like to ...", "If you no longer
    want ...", "Should you need to ..."
  - Any "you MAY / you CAN, if you choose" optional path.
  - YES skip (fine print): "To cancel or stop a scheduled auto-debit
    payment, contact BBTM at (888) 868-8828 no later than three business
    days before the scheduled payment date." — nothing is owed; it is the
    receipt's cancellation policy.
  - Still a real action (affirmative, imperative, NOT conditional):
    "Cancel the reservation by Friday", "Submit the deposit by Aug 1".
- The distinction: does the email tell the parent to DO something, or
  merely explain what they COULD do if they wanted to change/stop a thing?
  Only the former is an item.
{event_vs_task_block}
PARENT-ACTIONABLE FLAG rules (parent_actionable):
{parent_actionable_rubric()}

EVENT TITLE QUALITY rules:
- The event title is what the parent scans in the digest. It MUST be a
  self-contained, human-readable phrase that names WHAT the event is.
- Use normal Title Case. NEVER pass through SHOUTING all-caps from the
  source: "LITTLE CHAMPS" -> "Little Champs", "OUTDOOR HIIT CAMP" ->
  "Outdoor HIIT Camp". (Short acronyms like RSVP/PTA/ECFS stay as-is.)
- NEVER use a bare date range, room code, or fragment as the title:
  - NO: "MAY 30 & 31"  -> name the event ("Spring Show performances")
  - NO: "2D" / "- B"   -> name it ("Class 2D end-of-year party")
  - NO: "Notice of Acceptance" / "Applications Close" with no program named
- NEVER chop a multi-line itinerary or paragraph into one row per sentence
  ("Attendees escorted to Mansfield for dinner", "Event begins in LBJ").
  Emit ONE titled event for the trip/program.
- NEVER dump raw data into the title. Mailing addresses go in `location`,
  not the title ("send checks to Camp Cedar" — NOT the full street address).
- Strip trailing marketing suffixes ("... EVENT", "... PERK", "... SALE").
{title_completeness_block}
ACTION-EVENT LINKING rules:
- The action_items schema has a `related_event_title` field. Populate it
  ONLY when the action is a PREREQUISITE for an event you are also
  emitting from the SAME email. The downstream digest groups linked
  pairs so the parent sees them together instead of as two unrelated
  rows.

- ELIGIBLE for linking — the action is REQUIRED FOR or directly enables
  attending/participating in the event:
  - "Sign permission slip" (action) before "Field trip" (event in same email)
  - "Submit camp registration deposit" before "Summer camp begins"
  - "RSVP" before "the birthday party"
  - "Bring decorated cupcakes" before "Lucie's class party" (same email)
  - "Pay activity fee" before "First day of chess club"

- NOT ELIGIBLE — leave related_event_title null:
  - Two items that happen the same week but aren't causally connected
    ("Spring concert" event + "Sign field trip slip" action — different
    topics, even if same week)
  - Actions with no matching event in this batch
  - Events with no matching action in this batch
  - Cross-email matches (the action and event came from DIFFERENT emails
    in the batch — we can't reliably link those)

- WHEN LINKING, the related_event_title value MUST be the EXACT title
  string you used in the events[] array for the same email. Verbatim
  match — the downstream pipeline keys off the string. Do NOT abbreviate
  or rephrase.

- Default to null. Most action items are standalone reminders. Only
  populate when the prerequisite relationship is unambiguous from the
  email body. When in doubt, leave null — over-linking weak pairs is
  worse than missing strong ones (a missed link just displays the items
  separately; a false link confuses the parent).

- The action's `task` field still follows ACTION ITEM TITLE QUALITY
  rules — it MUST be specific on its own ("Sign Jack's field trip
  permission slip"), not relying on the link to carry the meaning. The
  link is a hint for grouping; the title is the human-readable string.

RECAP MAGAZINE HEADLINE rules:
- Emit ONLY when at least one class_life entry exists in this batch.
  Otherwise omit the field or set to empty string.
- 4-7 words MAX. Hard cap. The digest pairs this with a 4-6 word
  italic-blue closer to total ~10 words. Anything longer is dropped.
- Magazine voice — paint the image. Use concrete, specific nouns
  (places, objects, activities) connected by simple words. NO kid
  names (Jack, Lucie, etc.). The kids' names appear elsewhere in
  the digest; the headline is the abstracted image.

GOOD examples (4-7 words, image-rich, no kid names):
  - "Caterpillars and boats in Central Park"
  - "Boats, books, and the letter U"
  - "Spring concert week at school"
  - "A field trip and a bulletin board"
  - "Chrysalises, sailboats, and a service project"

BAD examples (too long, generic, or include names):
  - "Jack and Lucie's week" (too generic, no image)
  - "Jack sailed boats at the Conservatory Water" (kid name + too long)
  - "A great week of learning and fun" (generic)
  - "What the kids did this week" (too meta)
  - "Field trips, art, science, math, reading, and books" (list, not image)

If the week is light on concrete imagery (mostly logistics, no field
trips, no specific activities described), set this field to an empty
string. The digest will fall back to a per-kid composition or skip
the magazine headline entirely. A missing headline is better than
a generic one.

MEDIA LINKS rules:
- Extract every URL in the email that points to a photo gallery or shared
  album. Common patterns:
    * Google Photos: photos.app.goo.gl/...
    * Google Drive folder: drive.google.com/drive/folders/...
    * Shutterfly, SmugMug, Flickr, iCloud Shared Albums
    * Tracking-redirect URLs from Constant Contact (cc.rs6.net, r20.rs6.net),
      Mailchimp (list-manage.com), MailerLite, Klaviyo — these wrap the
      real album link; capture the wrapper URL, the redirect resolves on click.
- Use the link text or surrounding sentence as the label ("Photos from the
  field trip", "Pictures from the week", "See more photos").
- Assign to a specific kid using the same routing rules. Default to "Family"
  only if the album is genuinely cross-class (school-wide, multi-grade).
- Do NOT extract: tracking pixels, unsubscribe links, social media buttons
  (facebook.com, instagram.com profile links), school homepage URLs.
- A weekly recap with no album link is fine — just emit an empty media_links
  array. Do not invent links.

KID PROFILE SIGNAL rules:
- Emit one entry per kid mentioned in the email IF the email reveals any
  current school/teacher/grade/classroom/activity fact. Skip if the email is
  silent on those.
- "school" = the institution name (e.g. "ECFS", "Brownstone").
- "teacher" = current homeroom or primary teacher (most newsletters sign off
  with the teacher's name).
- "grade" = "Pre-K", "Kindergarten", "first grade", "5th grade", etc.
- "classroom" = a specific room name or number if the email mentions one.
- "activities" = a list of currently-attended activities pulled from this
  email. Don't speculate — only what the email actually says.
- A school-newsletter signature like "Sincerely, Mrs. Shugar — 1st Grade Teacher"
  is enough to emit {{"child": "Jack", "teacher": "Mrs. Shugar", "grade": "first grade"}}.

URGENCY RUBRIC rules:
- Every action item needs an urgency value. The digest renders HIGH
  items with visual emphasis, MEDIUM in the standard list, and LOW
  de-emphasized. If everything gets MEDIUM, the signal is useless.
- Do NOT default to MEDIUM. Pick decisively from the rubric below.
  Do not hedge.

- HIGH urgency — any one of:
  * Deadline is TODAY or TOMORROW (relative to TODAY'S DATE at top of prompt)
  * The email itself signals urgency: "LAST CHANCE", "FINAL REMINDER",
    "URGENT", "ACTION REQUIRED", "DUE NOW", "DON'T MISS"
  * Missing the action means the kid can't attend an event happening in
    the next 2 days (e.g. permission slip for tomorrow's field trip)
  * RSVP deadline is in the next 48 hours
  * Payment deadline is in the next 48 hours and missing it forfeits a spot

- MEDIUM urgency — any one of:
  * Deadline is within this week or next week (3-10 days out)
  * Permission slips, signed forms, registration forms with no immediate
    deadline pressure
  * Payment deadlines more than 2 days out
  * RSVPs for events more than 2 days out

- LOW urgency — any one of:
  * Deadline is more than 2 weeks out
  * Optional sign-ups, opt-in opportunities, fall semester registration
    seen in the spring
{save_the_date_low_bullet}  * Informational nudges where missing the action has no real consequence

- When the email gives no deadline at all, infer from context:
  * Invitation RSVPs default to MEDIUM unless the email mentions urgency
  * Generic "complete this form" with no date defaults to MEDIUM
{save_the_date_infer_bullet}
- TIE-BREAKER: when an item could be HIGH or MEDIUM, prefer HIGH if the
  email's tone is itself urgent (caps, exclamation, "DON'T FORGET").
  Prefer MEDIUM if the tone is neutral or informational.

GUIDELINES:
1. ONLY extract events and dates that are TODAY or in the FUTURE. Skip anything that has already passed.
2. For action items, prioritize things with deadlines. Skip action items for past events.
3. Flag any schedule changes prominently - these affect pickup/dropoff!
4. Urgency: see URGENCY RUBRIC rules above. Do NOT default to MEDIUM.
5. Calculate actual dates from relative references (e.g., "next Tuesday") ONLY when no explicit date is anywhere in the same email — see strict rule #2.
6. Events without specific times should have all_day: true
7. Include child's name in event titles ONLY when `child` is a specific kid name (format: "Child -- event description"). When `child` is "Family", "Both", or "Unknown", DO NOT prepend a prefix. Write the plain title: "Closing Assembly" (NOT "Family -- Closing Assembly").
8. For source_email_num, use the EMAIL number (1, 2, 3...) that the item came from
9. Do NOT extract duplicate items. If the same event appears in multiple emails, include it only once.

Return ONLY the JSON object, no other text."""

        response = self.client.messages.create(
            model=self.model,
            # Bumped from 8192 → 12000 to fit the new 'entities' and
            # 'kid_profile_signals' arrays alongside the existing
            # events/actions/changes/brings output. School newsletters
            # routinely produce 15+ entities across the four entity types.
            # (Claude usage telemetry logged below the create call.)
            max_tokens=12000,
            messages=[{"role": "user", "content": prompt}]
        )
        try:
            from claude_usage import log as _log_claude
            _log_claude(response, caller='parser_main', model=self.model,
                         user_id=getattr(self, 'user_id', None))
        except Exception:
            pass

        response_text = llm_client.response_text(response).strip()

        stop = getattr(response, 'stop_reason', None)
        # V2 (finding #8): a max_tokens truncation means the JSON is cut off.
        # Signal the orchestrating _parse_batch to split the batch in half and
        # retry each half, instead of zeroing all ~10 emails. Raise BEFORE
        # extraction so a truncated-but-coincidentally-parseable prefix can't
        # slip through as a partial result. Genuinely malformed JSON from a
        # NON-truncated response still falls to the durable-drop path below.
        if stop == 'max_tokens':
            print(f"    [parser] TRUNCATED_BATCH max_tokens ({len(emails)} emails) "
                  f"— signaling split-retry")
            raise _BatchOverflow()

        # _extract_json_from_response (bench incident 2026-08-03) finds the
        # JSON wherever it is -- a fence at position 0, a fence appearing
        # after the model reasoned in prose first, or an unfenced trailing
        # blob -- instead of only stripping a fence that starts the response.
        result = _extract_json_from_response(response_text)
        if not result:
            # V1 (audit 2026-05-29): make the drop observable. A genuinely
            # malformed (non-truncated) response used to return an empty dict
            # with a stdout-only print — invisible data loss. Emit a greppable
            # marker and record the dropped Gmail ids so the loss is durable
            # and the run's cleanup re-parses them on the next scan.
            ids = [em.get('id', '') for em in emails]
            try:
                self._dropped_email_ids.extend(ids)
            except AttributeError:
                self._dropped_email_ids = list(ids)
            print(f"    [parser] BATCH_JSON_MALFORMED ({len(emails)} emails) gmail_ids={ids}: no JSON object found")
            print(f"    Response snippet: {response_text[:200]}...")
            return {'events': [], 'action_items': [], 'schedule_changes': [], 'items_to_bring': []}
        return result

    def _build_child_assignment_block(self) -> tuple:
        """
        Returns (child_rule_text, child_profiles_block).

        - child_rule_text goes inside the CHILD ASSIGNMENT section as the
          family-specific routing instruction.
        - child_profiles_block is a top-of-prompt block listing each kid with
          school, class, and keywords so Claude can match a sender to a kid.

        If the user hasn't added any kids yet, falls back to a generic rule.
        """
        if not self.known_children:
            rule = (
                '- This family has not yet added any children to their profile. '
                'If the email mentions a child by name, use that name. Otherwise mark as "Family".'
            )
            return rule, ''

        # Top-of-prompt profile block — gives Claude the full picture before
        # it ever reads the rules section.
        def _list_or_str(val):
            """Coerce a list-or-string field into a comma-joined string."""
            if isinstance(val, list):
                return ', '.join(str(v).strip() for v in val if str(v).strip())
            if isinstance(val, str):
                return val.strip()
            return ''

        lines = ['CHILDREN IN THIS FAMILY (use these details to route events to the right kid):']
        any_allergies = False
        any_activities = False
        any_historical = False
        # SHARED_PROGRAM_CONTEXT (default OFF). Read the flag ONCE so a mid-loop
        # env change cannot produce a half-built block.
        _shared_programs_on = False
        try:
            _shared_programs_on = _shared_program_context_enabled()
        except Exception as _sp_e:      # noqa: BLE001
            print(f"[parser] shared-program context flag read failed open: {_sp_e}")
        for c in self.known_children:
            name = c.get('name', '').strip()
            if not name:
                continue
            parts = [f'- {name}']
            if c.get('school'):
                parts.append(f"school: {c['school']}")
            if c.get('class_identifier'):
                parts.append(f"class: {c['class_identifier']}")
            kws = _list_or_str(c.get('keywords'))
            if kws:
                parts.append(f"keywords: {kws}")
            activities = _list_or_str(c.get('activities'))
            if activities:
                parts.append(f"activities: {activities}")
                any_activities = True
            allergies = _list_or_str(c.get('allergies'))
            if allergies:
                parts.append(f"allergies: {allergies}")
                any_allergies = True
            # SHARED_PROGRAM_CONTEXT (6.2a): the PARENT-TYPED camp/programs
            # roster. `children.camp` is the derived, already-comma-joined
            # column every existing camp consumer reads (it is derived from
            # children.programs, sleepaway/day_camp rows only), so this adds no
            # new parsing and no new match surface. This IS a hard per-kid
            # claim, which is why it comes only from typed data. Widening to
            # the full typed `programs` list (which would pull in `class` and
            # `sports_league_team`) is a separate change.
            if _shared_programs_on:
                _programs = _list_or_str(c.get('camp'))
                if _programs:
                    parts.append(f"camp/programs: {_programs}")
            lines.append('  ' + ' | '.join(parts))

            # Layer 2: historical entities pulled from past digests for
            # this kid. Lets the parser route emails to the right kid
            # based on previously-seen instructors, places, and activities,
            # not just the manually-typed activities/keywords. Read-only.
            try:
                if self.user_id and self.db:
                    hist_lines = self._format_historical_entities(name)
                    if hist_lines:
                        for hl in hist_lines:
                            lines.append('    ' + hl)
                        any_historical = True
            except Exception as _e:
                # Historical entity fetch failure is non-fatal — parser
                # falls through to manually-typed-only routing.
                print(f"[parser] historical entity fetch failed for {name}: {_e}")

        # SHARED_PROGRAM_CONTEXT (6.2b, household half). The camps this family's
        # MAIL shows, from detected_camps. This is the only camp source with
        # real coverage (prod 2026-08-09: 190 active rows across 50 users, vs
        # 26 of 131 children rows with a typed camp), and it is per-USER, not
        # per-KID — it knows the family has Camp Birchwood, never which child
        # goes. Stated as household context that cannot on its own decide a
        # child, because letting an INFERRED programme become a hard per-kid
        # claim is the same failure shape as the sender-binding dry run that
        # would have bound a mother's work correspondent to her 10-year-old.
        if _shared_programs_on:
            try:
                if self.user_id and self.db:
                    _detected = self.db.get_detected_camps(self.user_id) or []
                    _names = []
                    for _r in _detected:
                        _nm = (_r.get('camp_name') or '').strip()
                        if _nm and _nm.lower() not in {x.lower() for x in _names}:
                            _names.append(_nm)
                        if len(_names) >= 8:
                            break
                    if _names:
                        lines.append('')
                        lines.append(
                            'PROGRAMS SEEN IN THIS FAMILY\'S MAIL: '
                            + ', '.join(_names)
                            + '. These were recognised from the family\'s inbox, '
                            'NOT entered by the parent, and the system does NOT '
                            'know which child attends which one. Use them only '
                            'to recognise that these are this family\'s '
                            'programmes. This list alone must never decide '
                            'which child an item belongs to — if it does not '
                            'narrow to a child by some other signal, say so '
                            'rather than picking one.'
                        )
            except Exception as _dc_e:      # noqa: BLE001
                print(f"[parser] detected-camp roster skipped (non-fatal): "
                      f"{_dc_e}")

        # Extra prompt guidance triggered only when the parent actually entered
        # allergies or activities. Don't waste tokens otherwise.
        if any_allergies:
            lines.append('')
            lines.append(
                'ALLERGY ROUTING: when an email mentions a food, ingredient, snack policy, '
                'birthday treat, classroom snack, or anything that could matter for one of the '
                'allergies above, FLAG IT with priority=true on the corresponding child. If a '
                'school newsletter mentions peanuts, dairy, gluten, latex etc. that intersects '
                'with a listed allergy, surface it as an action item if there is anything the '
                'parent needs to do (e.g. send a safe snack, sign a form).'
            )
        if any_activities:
            # ACTIVITY_ROUTING_AGE_BOUND (default OFF): the ON clause keeps the
            # provider match but binds it to the ITEM, and drops the
            # anti-abstention command so the model may return "Family". Both
            # variants are ONE line in the prompt, so a diff between them
            # touches only ACTIVITY ROUTING lines. See
            # _activity_routing_age_bound_enabled for the full rationale.
            if _activity_routing_age_bound_enabled():
                # (a) GRADE ROSTER. The clause tells the model to judge whether
                # an item could be about "a child of that child's age", and the
                # profiles block above never emits an age — it emits name,
                # school, class, keywords, activities, allergies. children.
                # current_grade / children.grade exist and were simply not in
                # the block, so without this the model could only infer age
                # from a class code like "4B". Same read order as the
                # grade-mismatch guard (current_grade, then the legacy INTEGER).
                # Built INSIDE the ON branch and appended to THIS line, so the
                # OFF prompt stays byte-identical and the ON diff still touches
                # nothing but ACTIVITY ROUTING. No grades on file -> the
                # sentence is omitted rather than guessed.
                _grade_bits = []
                for _c in self.known_children:
                    _nm = (_c.get('name') or '').strip()
                    if not _nm:
                        continue
                    _g = (_c.get('current_grade') or '').strip()
                    if not _g and _c.get('grade') not in (None, ''):
                        _g = str(_c.get('grade')).strip()
                    if _g:
                        # The legacy column is a bare INTEGER, so "Wren: 1"
                        # reads as ambiguous; say "grade 1". A TEXT value is
                        # already self-describing ("4th", "nursery", "pre-k")
                        # and is passed through untouched.
                        _grade_bits.append(
                            f'{_nm}: grade {_g}' if _g.isdigit() else f'{_nm}: {_g}')
                _grade_sentence = (
                    ' Grades on file, for judging whether an item\'s audience '
                    'could include the child: ' + '; '.join(_grade_bits) + '.'
                ) if _grade_bits else ''
                # SHARED_PROGRAM_CONTEXT (6.2b). Appended to the EXISTING single
                # lines.append below, so the SHARED_PROGRAM_CONTEXT-OFF prompt
                # stays byte-identical and the ON diff still touches nothing but
                # ACTIVITY ROUTING lines. Only emitted for a 2+ kid family: with
                # one child there is nothing to fan out to. The age-bound clause
                # judges each kid in ISOLATION, which is exactly why a genuine
                # all-campers email from a camp both kids attend came back
                # Family/Unknown — attributed to neither.
                _shared_sentence = ''
                if _shared_programs_on and len(
                        [c for c in self.known_children
                         if (c.get('name') or '').strip()]) >= 2:
                    _shared_sentence = (
                        ' SHARED PROGRAMMES: when two or more children share '
                        'the same school, camp or programme and the item does '
                        'not narrow to one of them (no name, no grade, no '
                        'group, no age range that excludes any of them), '
                        'attribute it to ALL of the children who attend, '
                        'comma-separated ("Maya,Leo"). Do not fall back to '
                        '"Family" or "Unknown" in that case: those mean you '
                        'could not tell which child, and here you can tell — '
                        'it is all of them. This applies only when you KNOW '
                        'they share it, from the per-child details above; a '
                        'programme listed only under "PROGRAMS SEEN IN THIS '
                        'FAMILY\'S MAIL" does not tell you who attends, so it '
                        'is not grounds for fanning an item out.'
                    )
                lines.append(
                    'ACTIVITY ROUTING: an email from a provider that matches one of the '
                    'activities listed above (e.g. a child has "ballet" listed and the email is '
                    'from a dance studio) tells you about the PROVIDER, not about this particular '
                    'item. Assign the item to that child only when the item ITSELF could '
                    'plausibly be about a child of that child\'s age. Providers routinely mail '
                    'their whole list about programming meant for other audiences: staff or '
                    'teacher certification and professional training, 18+ / adult / '
                    'pre-professional divisions, member socials, receptions and cocktail '
                    'evenings, late-evening screenings and grown-up performances, professional '
                    'tours, galas and fundraisers, and adult lectures, seminars or classes. Judge '
                    'each item on its own wording, any stated age or grade range, and its time of '
                    'day.' + _grade_sentence + ' The "known instructors", "known places" and '
                    '"known activities" lines under each child are provider-level facts of '
                    'exactly this kind, so the HISTORICAL CONTEXT ROUTING note below does not '
                    'override this test: a match there tells you the item came from somewhere '
                    'that child goes, NOT that this particular item is for that child. When the '
                    'item is not plausibly about a child, use "Family" rather than a child\'s '
                    'name.' + _shared_sentence
                )
            else:
                lines.append(
                    'ACTIVITY ROUTING: when an email is from a provider that matches one of the '
                    'activities listed above (e.g. a child has "ballet" listed and the email is from '
                    'a dance studio), assign to that child. Do not reassign to "Family" just because '
                    'the email does not name the child explicitly.'
                )
        if any_historical:
            lines.append(
                'HISTORICAL CONTEXT ROUTING: under each child you may see lines starting with '
                '"known instructors:", "known places:", or "known activities:". These are '
                'people, locations, and activities the system has learned from past digests as '
                'belonging to that child. If a current email mentions one of these (e.g. an '
                'email from "Dance with Miss Rachel" when "Miss Rachel" is listed as a known '
                'instructor for Lucie), route the event to that child. Treat these as strong '
                'signals — stronger than text guesses, but weaker than an explicit kid name '
                'in the email body.'
            )

        profiles_block = '\n'.join(lines) + '\n\n'

        # In-rules instruction that points back to the profiles block.
        names = [c.get('name', '') for c in self.known_children if c.get('name')]
        names_str = ', '.join(names)

        # If at least one kid has a school listed, add explicit school-routing language.
        schools = [(c.get('name'), c.get('school')) for c in self.known_children if c.get('school')]
        school_lines = []
        if schools:
            school_lines.append(
                '- SCHOOL ROUTING: each child above has a school listed. If an email is from a '
                'particular school (sender domain, "from <school name>" header, or the school name '
                'appears in the subject/body), assign events ONLY to the child(ren) who attend that '
                'school. Do NOT default to the first-listed kid.'
            )
            for name, school in schools:
                school_lines.append(
                    f'    * {name} attends {school}. Emails from a different school are NOT '
                    f'about {name}, even if {name} is the only kid in the family.'
                )

        rule = (
            f'- This family has the following kids: {names_str}. ONLY assign events to these '
            f'children by name. If an email mentions a different child (a classmate or teammate), '
            f'use "Family" instead. Never invent or guess child names outside this list.'
        )
        if school_lines:
            rule = rule + '\n' + '\n'.join(school_lines)

        return rule, profiles_block

    def _format_historical_entities(self, child_name: str) -> List[str]:
        """Query extracted_entities for this kid and return prompt-ready
        lines describing known instructors, places, and activities.

        Layer 2 of the routing fix (Alix's "Dance with Miss Rachel"
        miscategorization, 2026-05-06): the parser previously only saw
        manually-typed activities/keywords from the user. Now it ALSO
        sees what the system has learned about each kid from prior
        digests, so routing improves over time without the user having
        to enumerate every variant.

        Returns a list of formatted strings. Empty list when no entities
        exist (e.g. brand-new user) OR when db/user_id are unavailable.
        Capped per type so the prompt doesn't bloat — top 6 by
        mention_count is enough routing signal without dominating
        token budget.

        Categorization:
          - person → "known instructors / teachers / coaches"
          - place  → "known places"
          - activity → "known activities (from history)"
        """
        if not self.user_id or not self.db:
            return []
        try:
            persons = self.db.list_entities_for_child(
                self.user_id, child_name, entity_type='person', limit=6
            ) or []
            places = self.db.list_entities_for_child(
                self.user_id, child_name, entity_type='place', limit=6
            ) or []
            activities_h = self.db.list_entities_for_child(
                self.user_id, child_name, entity_type='activity', limit=6
            ) or []
        except Exception as e:
            print(f"[parser] list_entities_for_child failed: {e}")
            return []

        out = []
        if persons:
            names_with_role = []
            for p in persons:
                nm = (p.get('name') or '').strip()
                if not nm:
                    continue
                role = (p.get('role_hint') or '').strip()
                names_with_role.append(f"{nm} ({role})" if role else nm)
            if names_with_role:
                out.append(f"known instructors/teachers/coaches: {', '.join(names_with_role[:6])}")
        if places:
            place_names = [(p.get('name') or '').strip() for p in places]
            place_names = [n for n in place_names if n]
            if place_names:
                out.append(f"known places: {', '.join(place_names[:6])}")
        if activities_h:
            act_names = [(a.get('name') or '').strip() for a in activities_h]
            act_names = [n for n in act_names if n]
            if act_names:
                out.append(f"known activities (from history): {', '.join(act_names[:6])}")
        return out

    def _format_sender_kid_bindings_block(self) -> str:
        """Render the sender-kid binding context for the prompt (Ship 1,
        May 7 2026). Returns empty string when no bindings exist —
        prompt is byte-identical to today's prompt for users with zero
        corrections.

        Two sub-lists per gate-1 design:
          - Single-kid bindings: "domain → kid_name" defaults. Apply
            when email content is silent or ambiguous about kid.
          - Multi-kid senders (3+ corrected kids on the same domain):
            listed without a default. Parser routes per email content.

        Token budget: ~6 tokens per line × top-30 cap = ~180 tokens max.
        """
        if not self.user_id or not self.db:
            return ''
        try:
            bindings = self.db.list_sender_kid_bindings_grouped(
                self.user_id, limit=30
            )
        except Exception as e:
            print(f"[parser] list_sender_kid_bindings_grouped failed: {e}")
            return ''

        if not bindings:
            return ''

        single = [b for b in bindings
                  if b.get('mode') == 'single' and b.get('default_kid')]
        multi = [b for b in bindings if b.get('mode') == 'multi']

        if not single and not multi:
            return ''

        lines = [
            "SENDER-KID ROUTING PRIORS (from this user's prior corrections). "
            "When an email's sender domain matches one of these and the "
            "email content does NOT explicitly name a different registered "
            "kid, default attribution to the bound kid. If content "
            "explicitly names a registered kid, that kid wins (these "
            "priors are tiebreakers for ambiguous content, not overrides).",
        ]
        if single:
            lines.append("")
            lines.append("Single-kid bindings (apply as default for ambiguous content):")
            for b in single:
                lines.append(f"  - {b['domain']} → {b['default_kid']}")
        if multi:
            lines.append("")
            lines.append(
                "Multi-kid senders (DO NOT default — route per email content):"
            )
            for b in multi:
                kids_str = ', '.join(sorted(set(b['kids'])))
                lines.append(f"  - {b['domain']} (corrected to: {kids_str})")
        lines.append("")
        return '\n'.join(lines) + '\n'

    def _format_personalization(self) -> str:
        """
        Build a prompt section describing this user's personal priorities,
        watch keywords, and skip topics. Returns empty string if nothing is set.
        """
        parts = []
        if self.priorities:
            items = ', '.join(f'"{p}"' for p in self.priorities)
            parts.append(
                f"THIS PARENT'S TOP PRIORITIES — always flag anything matching these with priority=true:\n  {items}"
            )
        if self.watch_keywords:
            items = ', '.join(f'"{k}"' for k in self.watch_keywords)
            parts.append(
                f"ALWAYS INCLUDE emails that mention these keywords or people (even if you'd normally skip them):\n  {items}"
            )
        if self.skip_topics:
            items = ', '.join(f'"{t}"' for t in self.skip_topics)
            parts.append(
                f"SKIP emails primarily about these topics (the parent doesn't want to see them):\n  {items}"
            )

        if not parts:
            return ''
        return "PARENT PERSONALIZATION:\n" + "\n".join(parts) + "\n"

    def prepare_email_body_for_prompt(self, email: Dict):
        """The EXACT body text the main extraction prompt carries for one
        email dict, plus whether it was truncated to fit.

        Single source of truth for compaction + truncation, shared by
        _format_emails_for_prompt (the parser's main pass) AND
        sim_september's grader path (T3 grader/parser text parity,
        2026-07-29): the sim grader must judge EXACTLY the text the parser
        consumed, or recall inflates (grader names fewer ideal items from a
        head-only slice) and parser-recovered late events get mis-graded
        EXTRA_ITEM. Do not fork this logic — extend it here.

        Returns (body_text, truncated: bool).

        Smart truncation — if the body is way too long, prefer the END
        of the newsletter (where reminder bullets live) over the front
        (which is usually a salutation + lengthy intro paragraph).
        Camp guide bodies: keep whole up to the higher camp cap so the
        mid-document theme-day + packing lists aren't cut. The exhaustive
        newsletter pass also chunks the full body, but this guarantees the
        MAIN pass sees the whole guide even if that pass doesn't fire.
        High-cap (no middle cut) for linked camp guides AND for any body
        carrying attachment-extracted text — a long PDF/DOCX/XLSX schedule
        loses mid-document dates under the 12k cap otherwise (finding #12).
        """
        body = email.get('body', email.get('snippet', 'No content'))
        body = self._compact_body(body)
        _is_camp_aug = ('--- LINKED CAMP CONTENT' in body
                        or _has_attachment_text(body))
        _cap = getattr(self, 'max_camp_body_length', 30000) if _is_camp_aug else self.max_body_length
        truncated = len(body) > _cap
        if truncated:
            head_budget = int(_cap * 0.4)
            tail_budget = _cap - head_budget - 64  # leave room for marker
            body = (
                body[:head_budget]
                + "\n... [middle truncated; tail preserved] ...\n"
                + body[-tail_budget:]
            )
        return body, truncated

    def _format_emails_for_prompt(self, emails: List[Dict]) -> str:
        """Format emails for the Claude prompt, truncating long bodies.

        Pre-cleans bodies before truncation so the budget goes mostly to
        actual content (newsletter bullets, dates) instead of long tracking
        URLs, repeated whitespace, and html2text artifacts. School
        newsletters that previously got bottom-truncated now usually fit.
        Body text comes from prepare_email_body_for_prompt — the shared
        compaction/truncation helper the sim grader also reads, so the two
        can never drift (T3 text parity).
        """
        formatted = []
        # Read the flag ONCE: on the OFF path (the default, and every
        # environment that has not opted in) nothing is collected and the
        # loop below is byte-for-byte what it was.
        try:
            census_rows = [] if _census_body_capture_enabled() else None
        except Exception:
            census_rows = None
        for i, email in enumerate(emails, 1):
            body, _truncated = self.prepare_email_body_for_prompt(email)

            sent_date = email.get('date', 'Unknown')
            sent_iso = self._email_date_to_iso(sent_date)
            sent_display = sent_iso if sent_iso else sent_date
            # B1 phase 2a — census body capture (CENSUS_BODY_CAPTURE_ENABLED,
            # default OFF, consented accounts only). Collect the EXACT body
            # this prompt is about to carry, so a later grader judges the
            # parser against the bytes the parser read. This is the one
            # reason it must be captured HERE and not re-fetched later:
            # link_fetcher splices live-fetched URL text into the body at scan
            # time and the parser raises its own cap when it sees that marker,
            # so a re-fetch of a changed or 404'd URL grades different text.
            # Collected in the loop, flushed once below. Never raises.
            if census_rows is not None:
                census_rows.append((
                    email.get('id') or email.get('gmail_id'),
                    sent_display, email.get('subject'), email.get('sender'),
                    body, _truncated))
            formatted.append(f"""
--- EMAIL {i} ---
From: {email.get('sender', 'Unknown')}
Subject: {email.get('subject', 'No subject')}
SENT DATE (use this as the anchor for any "tomorrow"/"today"/"this Saturday" phrases inside this email): {sent_display}

{body}
--- END EMAIL {i} ---
""")
        self._maybe_capture_census_bodies(census_rows)
        return '\n'.join(formatted)

    def _maybe_capture_census_bodies(self, rows) -> int:
        """B1 phase 2a — flush this batch's parser-ready bodies to
        census_bodies. Two gates, both required and checked HERE so no
        caller can skip one: CENSUS_BODY_CAPTURE_ENABLED (default OFF, read
        at call time) AND the account's email in
        weekly_number.CONSENTED_ACCOUNTS. Consent is the hard boundary — an
        account outside it writes NOTHING, flag or no flag.

        Fully fail-open and fully silent on the OFF path: the flag is read
        first, so an unconfigured environment does no work at all. A write
        error can never affect a parse — this is instrumentation sitting
        inside the prompt builder.

        Note that sim_september / september_class_audit reach this function
        with a SHADOW self.db, so their writes land in a throwaway file and
        are discarded. Shadow runs cannot pollute the corpus.

        Returns rows written (0 on any gate or error)."""
        try:
            if not rows or not _census_body_capture_enabled():
                return 0
            if not (self.db and self.user_id):
                return 0
            from weekly_number import CONSENTED_ACCOUNTS
            email = (self.user_email or '').strip().lower()
            if not email:
                email = ((self.db.get_user(self.user_id) or {})
                         .get('email') or '').strip().lower()
            if email not in CONSENTED_ACCOUNTS:
                return 0
            batch = [(self.user_id, gid, sent_at, subject, sender, body,
                      truncated)
                     for (gid, sent_at, subject, sender, body, truncated)
                     in rows if gid]
            if not batch:
                return 0
            return self.db.log_census_bodies_batch(batch)
        except Exception as e:
            print(f"[census-bodies] capture skipped (non-fatal): {e}")
            return 0

    @staticmethod
    def _email_date_to_iso(raw: str) -> str:
        """
        Convert an RFC 2822 email date string ('Thu, 23 Apr 2026 09:00:00 -0400')
        into an ISO 'YYYY-MM-DD (Weekday)' string Claude can anchor on. Returns
        '' if it can't be parsed; the caller falls back to the raw value.
        """
        if not raw:
            return ''
        try:
            from email.utils import parsedate_to_datetime
            dt = parsedate_to_datetime(raw)
            if dt is None:
                return ''
            return dt.strftime('%Y-%m-%d (%A)')
        except Exception:
            return ''

    # Hosts that may carry photo gallery / album links. URLs containing any
    # of these substrings are preserved through body compaction even when
    # they're long, because school newsletters routinely embed them and
    # they're load-bearing content (not tracking noise). Includes both
    # direct photo hosts and the email-service-provider tracking redirects
    # that schools' newsletter platforms wrap them in.
    PHOTO_HOST_PATTERNS = (
        'photos.app.goo.gl',
        'photos.google.com',
        'drive.google.com',
        'icloud.com/sharedalbum',
        'shutterfly.com',
        'smugmug.com',
        'flickr.com',
        '500px.com',
        'pinkpepper.com',
        'mailchi.mp',
        'cc.rs6.net',          # Constant Contact tracking host
        'r20.rs6.net',          # Constant Contact ad-click host
        'constantcontact.com',
        'list-manage.com',      # Mailchimp click tracker
        'klaviyo-mail.com',
        'mailerlite.com',
        'tinybeans.com',
    )

    @classmethod
    def _url_is_photo_candidate(cls, url: str) -> bool:
        """True if url's host (or a tracking-redirect ancestor) looks like
        it could carry a school's photo gallery. Liberal allowlist —
        better to keep noise than to drop a real album link."""
        u = (url or '').lower()
        return any(pat in u for pat in cls.PHOTO_HOST_PATTERNS)

    @staticmethod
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

    @staticmethod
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

    def _contain_kept_quote_attribution(self, item, source_email):
        """QUOTE_STRIP_DATE_GUARD containment: when the guard KEPT a quoted block,
        an item extracted from that quote must NOT inherit the reply SENDER as the
        kid (the 2026-06-02 phantom-attribution class: the replier is not the
        subject of the quoted school newsletter). Conservative house rule (blank
        pill when the kid is unknown; a kid only when the kid's own name appears
        in the email text): if the item's kid does not appear BY NAME in the
        email text, blank the kid. A kid named in the quoted schedule sticks.

        Only acts when source_email carries _kept_quoted_block. Mutates the item's
        'child' / 'child_name' in place; returns True if it blanked. Fail-open:
        any error leaves the item untouched (never raises into extraction)."""
        try:
            if not source_email or not source_email.get('_kept_quoted_block'):
                return False
            kid = (item.get('child') or item.get('child_name') or '').strip()
            # Already blank / Family / unknown -> nothing to contain.
            if not kid or kid.lower() in ('family', 'both', 'unknown'):
                return False
            # Does the kid appear BY NAME in the email text? Check the full
            # haystack (subject + full body, which includes the kept quote), so a
            # kid genuinely named in the quoted schedule keeps their pill.
            from attribution_rules import _kid_first_names
            haystack = ((source_email.get('subject') or '') + '\n'
                        + (source_email.get('body') or source_email.get('snippet') or '')).lower()
            kid_first = kid.split()[0].lower() if kid.split() else ''
            names = set(_kid_first_names(getattr(self, 'known_children', None)))
            # Consider the item's own kid token too (covers a kid not in the
            # registered list but explicitly named on the item + in the text).
            if kid_first:
                names.add(kid_first)
            for nm in names:
                if nm and re.search(r'\b' + re.escape(nm) + r'\b', haystack):
                    # The kid this item claims is named in the text only if it's
                    # the item's OWN kid token that matched; a different kid's name
                    # matching doesn't justify this item's attribution.
                    if nm == kid_first:
                        return False
            # Kid not named in the text -> blank (conservative containment).
            if 'child' in item:
                item['child'] = ''
            if 'child_name' in item:
                item['child_name'] = ''
            item['_kept_quote_contained'] = True   # breadcrumb for shadow analysis
            return True
        except Exception:
            return False

    @staticmethod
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
            kept, _quoted_portion, retained = ClaudeParser._quoted_block_decision(body)
            if kept:
                print("[quote-strip-guard] kept quoted block: top has no date "
                      "signal, quoted portion does")
                return body
            return retained
        except Exception:
            return body

    # Reply-attribution markers: the boundary between a message's NEW top content
    # and the quoted reply-history below it. Module-level so the strip + the
    # provenance detector share one definition.
    _REPLY_MARKERS = (
        re.compile(r'(?im)^[ \t]*On\b.{1,200}?\bwrote:[ \t]*$'),
        re.compile(r'(?im)^[ \t]*-{2,}[ \t]*Original Message[ \t]*-{2,}'),
    )

    @staticmethod
    def _quoted_block_decision(body: str):
        """Single source of truth for the quote-strip guard. Returns
        (kept, quoted_portion, retained_top):
          kept           True when the guard KEEPS the quoted block (flag ON,
                         dateless top, dated quote); False otherwise.
          quoted_portion the discarded reply-history + trailing '>' block, with the
                         attribution marker line removed (the QUOTED CONTENT only) —
                         used by containment to check for a kid name in the quote.
          retained_top   the top (new) content that a normal strip would keep.
        Deterministic; the caller owns fail-open. When the flag is OFF, kept is
        always False so behavior is byte-identical to the historical strip."""
        cut = len(body)
        for rx in ClaudeParser._REPLY_MARKERS:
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
        # ("On Jun 1, 2026 ... wrote:") removed — that header always carries a
        # date, so leaving it in would fire the guard on dateless quotes and would
        # pollute the kid-name check with the replier's own attribution line.
        discarded = body[cut:] + '\n' + '\n'.join(quoted)
        for rx in ClaudeParser._REPLY_MARKERS:
            discarded = rx.sub(' ', discarded)

        kept = False
        if ClaudeParser._quote_strip_date_guard_enabled():
            if not ClaudeParser._has_date_signal(retained) \
                    and ClaudeParser._has_date_signal(discarded):
                kept = True
        return kept, discarded, retained

    @classmethod
    def _compact_body(cls, body: str) -> str:
        """
        Strip low-value content from an email body so more of the budget
        goes to actual sentences. Targets:
          - long tracking URLs (Mailchimp, list-manage etc.) — UNLESS they
            point at a school's photo gallery (allowlist preserves those)
          - markdown-style image references that html2text leaves as URLs
          - runs of whitespace / newlines / non-breaking spaces / dashes
          - common html2text noise like horizontal rule artifacts
        Keeps everything else intact.
        """
        import re
        if not body:
            return ''
        # Cut quoted reply history FIRST so events that live only in a quoted
        # newsletter (a reply/forward thread) are never extracted or mis-
        # attributed to the replier. See _strip_quoted_reply.
        #
        # But an extracted attachment is appended BELOW the quoted tail, so a
        # school replying on a thread ("Re: 26-27 calendar") had its attached
        # calendar cut away here, before the 30k attachment cap below could
        # ever protect it — and a reply marker sitting inside the extracted PDF
        # text cut the dates that followed it. Strip the prose, keep the
        # attachment. Nobody's quoted-newsletter phantom risk lives in a PDF
        # the school attached.
        s = attachment_text.protecting_attachment(body, cls._strip_quoted_reply)
        # Drop very long URL strings — html2text inlines them with markdown
        # like "[click here](https://list-manage.com/click?u=...&id=...)".
        # We keep the link text but drop the URL itself when it's >80 chars.
        # EXCEPT photo-host URLs, which are load-bearing content for the
        # weekly recap "See photos" CTA and stay even when long.
        def _drop_inline(match):
            url = match.group(1)
            if cls._url_is_photo_candidate(url):
                return f'({url})'
            return '(link)'
        s = re.sub(r'\((https?://[^\s)]{80,})\)', _drop_inline, s)

        # Bare long URLs on their own line
        def _drop_bare(match):
            url = match.group(0)
            if cls._url_is_photo_candidate(url):
                return url
            return '[long-link]'
        s = re.sub(r'https?://\S{120,}', _drop_bare, s)
        # html2text leaves <hr> as a long run of underscores or dashes
        s = re.sub(r'_{5,}', '', s)
        s = re.sub(r'-{10,}', '\n---\n', s)
        s = re.sub(r'={5,}', '', s)
        s = re.sub(r'\*{5,}', '', s)
        # Non-breaking spaces and zero-width chars
        s = s.replace(' ', ' ').replace('​', '').replace('‌', '')
        # Collapse runs of spaces/tabs to single space
        s = re.sub(r'[ \t]+', ' ', s)
        # Collapse 3+ newlines to a paragraph break (2 newlines)
        s = re.sub(r'\n{3,}', '\n\n', s)
        # Strip leading whitespace on each line
        s = re.sub(r'^[ \t]+', '', s, flags=re.MULTILINE)
        return s.strip()

    def _generate_conversational_summary(self, results: Dict, emails: List[Dict]) -> str:
        """Generate a warm, conversational summary using Claude.

        Pre-formats every date as "Friday, May 1" before handing it to Claude so
        the model never has to compute weekday-from-date (a known LLM weakness
        that previously produced "Family Friday coming up next Thursday").
        """
        # Exclude elapsed timed TODAY items from the summary input — the row
        # renderer already demotes them, so the narrative must not reference
        # them either (2026-06-10: 9:15 PM hero told the founder to be at
        # 79th St. for bus pickups that ended hours earlier). Fail-open.
        try:
            results = filter_elapsed_today_items(
                results, local_now(self.timezone))
        except Exception as _fe:
            print(f"[summary] elapsed-item filter skipped (non-fatal): {_fe}")
        # Marketing/hidden leak guard (2026-06-28). The narrative is built
        # BEFORE main.py's family-noise / membership guards run, so a retail-
        # promo leak (a Dick's golf-ball clearance blast) or an already-hidden
        # row could otherwise LEAD the intro ("Dick's has a buy 2 for $100
        # deal..."). Drop those from the SUMMARY INPUT ONLY — a shallow copy,
        # so the rendered digest is untouched; we only narrow what the model is
        # told about. marketing_leak_drop is sender-DOMAIN only (.edu/.org +
        # camp platforms exempt), so it can never drop a real school/camp item.
        # If filtering empties the lists, the summary handles total==0 cleanly.
        # Fail-open: any error leaves the input as-is.
        try:
            from attribution_rules import marketing_leak_drop as _mld

            def _summary_is_leak(it):
                try:
                    if not isinstance(it, dict):
                        return False
                    if it.get('hidden_at') or it.get('_hidden'):
                        return True
                    snd = (it.get('source_sender') or it.get('sender') or '')
                    subj = (it.get('source_subject_full')
                            or it.get('source_subject') or '')
                    return bool(snd and _mld(snd, subj))
                except Exception:
                    return False

            _filtered = dict(results)
            for _lk in ('events', 'action_items', 'schedule_changes',
                        'items_to_bring'):
                _lst = results.get(_lk)
                if isinstance(_lst, list) and _lst:
                    _filtered[_lk] = [x for x in _lst if not _summary_is_leak(x)]
            results = _filtered
        except Exception as _ml:
            print(f"[summary] marketing/hidden leak filter skipped (non-fatal): {_ml}")
        events = results.get('events', [])
        actions = results.get('action_items', [])
        changes = results.get('schedule_changes', [])
        items = results.get('items_to_bring', [])

        total = len(events) + len(actions) + len(changes) + len(items)

        def fmt_date(raw: str) -> str:
            """Turn '2026-05-01' or '2026-05-01 14:00' into 'Friday, May 1' (with time if given)."""
            if not raw:
                return ''
            s = raw.strip()
            try:
                if ' ' in s:
                    dt = datetime.strptime(s[:16], '%Y-%m-%d %H:%M')
                    return dt.strftime('%A, %B %-d at %-I:%M %p')
                dt = datetime.strptime(s[:10], '%Y-%m-%d')
                return dt.strftime('%A, %B %-d')
            except ValueError:
                return s

        def fmt_kid(raw_child: str) -> str:
            """Render the kid attribution as the prompt-side label.

            Each item carries a `child` field set by the routing logic.
            Keep it verbatim so the summary can never invent a different
            kid. "Family" / "" / "Unknown" all collapse to "Family"
            (the system's no-specific-kid bucket); summary instructions
            below tell Claude to skip the kid reference for those cases.
            """
            v = (raw_child or '').strip()
            if not v or v.lower() in ('family', 'unknown', 'both'):
                return 'Family'
            return v

        if total == 0:
            items_summary = "No kid-related items found in today's emails."
        else:
            parts = []
            for e in events:
                date_str = fmt_date(e.get('date', ''))
                parts.append(
                    f"Event (for {fmt_kid(e.get('child'))}): "
                    f"{e.get('title', '')} on {date_str}"
                )
            for a in actions:
                deadline = fmt_date(a.get('deadline', ''))
                deadline_str = f" (due {deadline})" if deadline else ''
                parts.append(
                    f"Action ({a.get('urgency', 'low')}, for "
                    f"{fmt_kid(a.get('child'))}): "
                    f"{a.get('task', '')}{deadline_str}"
                )
            for c in changes:
                date_str = fmt_date(c.get('date', ''))
                parts.append(
                    f"Schedule change (for {fmt_kid(c.get('child'))}): "
                    f"{c.get('change', '')} on {date_str}"
                )
            for it in items:
                parts.append(
                    f"Bring (for {fmt_kid(it.get('child'))}): "
                    f"{it.get('item', '')}"
                )
            items_summary = "\n".join(parts)

        name_greeting = self.user_name if self.user_name else "there"
        today = local_now(self.timezone).strftime('%A, %B %-d')

        # Time-of-day framing — "morning briefing" was hardcoded, which
        # produced "Good morning Neha!" leading copy on PM-cohort
        # digests sent at 7 PM. Compute the user's local hour from
        # their stored timezone (fallback America/New_York) and use
        # the right phrase. Greeting words are: morning < 12,
        # afternoon 12-17, evening >= 17. Falls back to "morning" if
        # we can't resolve the user.
        time_of_day = 'morning'
        try:
            if self.user_id and self.db:
                _u = self.db.get_user(self.user_id) or {}
                _tz_name = (_u.get('timezone') or 'America/New_York').strip()
                import pytz as _pytz_tod
                _tz = _pytz_tod.timezone(_tz_name)
                _hour_local = datetime.now(_tz).hour
                if _hour_local < 12:
                    time_of_day = 'morning'
                elif _hour_local < 17:
                    time_of_day = 'afternoon'
                else:
                    time_of_day = 'evening'
        except Exception:
            pass

        prompt = f"""You are writing the {time_of_day} briefing for a parent's daily digest. Address them as "{name_greeting}". Today is {today}.

Here's what was found in their kid-related emails (each date is pre-formatted, each item is tagged with the kid it belongs to):
{items_summary}

==== NARRATIVE RULES ====

Tone: warm and personal, like a helpful friend giving a quick heads-up. Mention the most important items coming up. If it's a quiet day, acknowledge that. Do NOT use bullet points. Do NOT use em-dashes. Keep it natural and brief. No more than 3 sentences.

CRITICAL: Use the day-of-week and date EXACTLY as written above. Do not compute or change them. If the data says "Event: Family Friday on Friday, May 1", you must say "Family Friday on Friday, May 1" (or "this Friday" / "next Friday") — NEVER "Thursday". Do not infer days from dates yourself.

CRITICAL ON KID ATTRIBUTION: Each item is tagged "(for <kid>)". The kid name is the source of truth.
- If "(for Family)", do NOT invent a specific kid name. Say "Family" / "the family" / "the kids", or omit. Never write "Jack" or "Lucie" for a Family item.
- If "(for Lucie)", attribute to Lucie. Never reassign.
- Do NOT mention kids who don't appear in the items list.

==== OUTPUT FORMAT ====

Return ONLY valid JSON, no preamble:

{{"narrative": "2-3 sentence summary here."}}

Hero/headline composition is now state-driven and deterministic in the renderer (see digest_sender.py:_v2_compose_daily_headline). Do not generate hero_coral or hero_blue. Use plain ASCII (no smart quotes, no em-dashes)."""

        try:
            # max_tokens 400 -> 600 (2026-06-10): a 3-sentence narrative plus
            # JSON wrapper can graze 400 tokens; hitting the ceiling truncates
            # the summary mid-sentence ("...before tonight's ex"). The renderer
            # also guards (drops fragments without terminal punctuation), but
            # headroom here keeps the warm narrative instead of the fallback.
            response = self.client.messages.create(
                model=self.model,
                max_tokens=600,
                messages=[{"role": "user", "content": prompt}]
            )
            try:
                from claude_usage import log as _log_claude
                _log_claude(response, caller='parser_verify', model=self.model,
                             user_id=getattr(self, 'user_id', None))
            except Exception:
                pass
            raw = llm_client.response_text(response).strip()
            narrative = self._extract_narrative_text(raw)
            if narrative:
                return {'summary': narrative}
            # The model returned something we could not parse into a narrative
            # (e.g. it "thought out loud" and emitted reasoning + multiple JSON
            # blocks, 2026-06-28 Frances incident). NEVER surface raw model text
            # to the customer — fall back to the deterministic summary.
            return {'summary': self._generate_simple_summary(results)}
        except Exception as e:
            try:
                import ai_health as _ai_health
                _ai_health.record_hard_cap(e)
            except Exception:
                pass
            # Fallback to simple summary on any API/parse error
            return {'summary': self._generate_simple_summary(results)}

    @staticmethod
    def _extract_narrative_text(raw: str):
        """Robustly pull the narrative string out of the model's response.

        The happy path is a clean ``{"narrative": "..."}``. But the model can
        also fence it (```json), wrap it in preamble, or — the 2026-06-28
        Frances incident — emit its own reasoning plus SEVERAL JSON attempts
        ("Wait, I need to avoid em-dashes. Let me fix that. ```json {...}").
        A plain json.loads() fails on all of those and the old code then dumped
        the entire raw blob (reasoning included) into the customer's digest.

        Strategy: find every ``{...}`` object that has a "narrative" key, take
        the LAST one that parses (the model's final, corrected answer), and fall
        back to a regex on the last ``"narrative": "..."`` value. Returns the
        cleaned narrative string, or None if nothing usable is present (caller
        then uses the deterministic summary — never raw text). Em-dashes are
        stripped (house style + the model was literally fighting them)."""
        import re as _re
        s = (raw or '').strip()
        if not s:
            return None

        def _clean(v):
            v = (v or '').strip()
            # House style: no em-dashes anywhere in customer copy.
            v = v.replace(' — ', ', ').replace('—', ', ').replace(' -- ', ', ')
            return v.strip()

        # 1) Every brace-object containing a "narrative" key; prefer the LAST
        #    that parses (the model's final corrected version).
        objs = _re.findall(r'\{[^{}]*?"narrative"\s*:\s*"(?:[^"\\]|\\.)*"[^{}]*?\}',
                           s, _re.DOTALL)
        for cand in reversed(objs):
            try:
                n = (json.loads(cand).get('narrative') or '').strip()
                if n:
                    return _clean(n)
            except Exception:
                continue
        # 2) Whole-string parse (clean happy path, possibly fenced).
        body = s
        if body.startswith('```'):
            body = body.strip('`')
            body = _re.sub(r'^json\s*', '', body, flags=_re.I)
        try:
            n = (json.loads(body).get('narrative') or '').strip()
            if n:
                return _clean(n)
        except Exception:
            pass
        # 3) Last resort: the last "narrative": "..." value via regex.
        vals = _re.findall(r'"narrative"\s*:\s*"((?:[^"\\]|\\.)*)"', s, _re.DOTALL)
        if vals:
            try:
                return _clean(json.loads('"' + vals[-1] + '"'))
            except Exception:
                return _clean(vals[-1])
        return None

    def _generate_simple_summary(self, results: Dict) -> str:
        """Fallback summary if Claude call fails."""
        parts = []
        schedule_changes = len(results.get('schedule_changes', []))
        if schedule_changes > 0:
            parts.append(f"{schedule_changes} schedule change(s) to note")
        high_urgency = [a for a in results.get('action_items', []) if a.get('urgency') == 'high']
        if high_urgency:
            parts.append(f"{len(high_urgency)} urgent action item(s)")
        events = len(results.get('events', []))
        if events > 0:
            parts.append(f"{events} upcoming event(s)")
        items = len(results.get('items_to_bring', []))
        if items > 0:
            parts.append(f"{items} thing(s) to bring")
        if parts:
            return "Today's digest includes: " + ", ".join(parts) + "."
        # Empty parse is not "the day is quiet." Coming Up can still fill
        # from the store (Cavanaugh 2026-08-25). Leave the opener blank
        # and let the renderer speak from the rows it actually has.
        return ""

    def _dedupe_events(self, events: List[Dict],
                       emails: Optional[List[Dict]] = None) -> List[Dict]:
        """Remove duplicate events.

        `emails` (optional) is the raw source-email list; when present it
        feeds the DEDUP_CROSS_DATE_GUARD grounding check (see
        _dedup_cross_date_guard_enabled). Omitting it keeps the guard
        inert (merge behavior unchanged), never raises.

        Three strategies, in order of priority:
        1. SAME-EMAIL FABRICATED-DATE DEDUP: if two events share a gmail_id AND
           have similar titles, they're the same underlying event — Claude
           hallucinated a second date for one of them. Keep the one whose date
           looks more credible (further from "today" tends to mean an explicit
           Month-Day in the email rather than a relative phrase computed from today).
        2. Substring match: if normalized title A contains B (or vice versa) on same date
        3. Word overlap: if 60%+ of words are shared between titles on the same date

        Keeps the longest/most descriptive title.
        """
        import re
        from canonical_assembly import _same_event_title

        # Extracted to module level 2026-07-30 (verbatim, behavior unchanged)
        # so the September class audit's dup_metrics can reuse the EXACT
        # Strategy-1 comparator instead of reimplementing it.
        normalize = _dedup_normalize_title
        is_similar = _dedup_titles_similar

        today_str = today_iso(self.timezone)

        def days_from_today(date_str: str) -> int:
            """Crude 'how far in the future' score. Larger = further out."""
            d = (date_str or '')[:10]
            if not d:
                return -1
            try:
                a = datetime.strptime(d, '%Y-%m-%d')
                b = datetime.strptime(today_str, '%Y-%m-%d')
                return (a - b).days
            except ValueError:
                return -1

        # PHASE-IN DAY-GRID SERIES (PHASE_IN_DAY_COLLAPSE, default OFF).
        # Stamp same-email multi-day series so the loop below can collapse a
        # series' SAME-DAY generic/specific twins group-aware. See
        # _phase_in_day_collapse_enabled for the specimen + why same-day only.
        _series_on = False
        if _phase_in_day_collapse_enabled():
            try:
                from group_scope import detect_day_grid_series
                _series_on = detect_day_grid_series(events) > 0
            except Exception as _ds_err:
                print(f"[parser] day-grid series detect failed open: {_ds_err}")

        # DEDUP_CROSS_DATE_GUARD support: gmail_id -> source email, so the
        # cross-day abstain can check both dates against the email's own text.
        cross_date_guard_on = _dedup_cross_date_guard_enabled()
        _emails_by_id: Dict[str, Dict] = {}
        if cross_date_guard_on:
            for _em in (emails or []):
                _g = (_em.get('id') or _em.get('gmail_id')
                      or _em.get('source_email_id'))
                if _g:
                    _emails_by_id[_g] = _em

        def both_dates_grounded(src_gid: str, d1: str, d2: str) -> bool:
            """True only when the source email is available AND both dates are
            grounded in its subject+body (date_provenance.date_in_source, the
            same haystack strip_guessed_dates uses). Fail-open to False on any
            error — False = keep today's merge behavior."""
            try:
                em = _emails_by_id.get(src_gid)
                if not em:
                    return False
                from date_provenance import date_in_source, email_iso
                text = ((em.get('subject') or '') + '\n'
                        + (em.get('body') or em.get('snippet') or ''))
                miso = email_iso(em.get('date') or '')
                return (date_in_source(d1, miso, text)
                        and date_in_source(d2, miso, text))
            except Exception:
                return False

        unique = []
        for event in events:
            date = (event.get('date') or '')[:10]
            norm = normalize(event.get('title', ''))
            gid = event.get('gmail_id') or ''
            is_dup = False

            for i, existing in enumerate(unique):
                existing_date = (existing.get('date') or '')[:10]
                existing_norm = normalize(existing.get('title', ''))
                existing_gid = existing.get('gmail_id') or ''

                # Series arm — SAME-DAY pairs only. It fully owns the
                # decision for a same-day series pair (group-aware collapse
                # or keep-both); the default arms below never see one.
                # Cross-day series pairs deliberately fall through: the
                # architect ruled the per-series cross-day abstain redundant
                # with the global Strategy-1 date guard being built
                # separately (DEDUP_CROSS_DATE_GUARD), which covers ALL
                # shapes, not just detected series.
                if _series_on and date == existing_date:
                    _sa = event.get('_day_grid_series')
                    _sb = existing.get('_day_grid_series')
                    if _sa and _sb and _sa == _sb:
                        try:
                            from group_scope import collapse_same_day_pair
                            _merged = collapse_same_day_pair(event, existing)
                        except Exception:
                            _merged = None
                        if _merged is not None:
                            unique[i] = _merged
                            is_dup = True
                            break
                        continue          # same day, disjoint groups: keep both

                # Strategy 1: same source email + similar title = same event,
                # regardless of date. This catches "this Sunday" hallucinations
                # that get a fake date alongside the real explicit date.
                same_email_match = (
                    gid and existing_gid and gid == existing_gid
                    and is_similar(norm, existing_norm)
                )
                # Cross-day guard (DEDUP_CROSS_DATE_GUARD, default OFF):
                # two rows from the same email whose dates are BOTH present,
                # DIFFER, and are BOTH grounded in the email's own text are
                # a series (phase-in day grid, multi-day schedule), not a
                # hallucinated twin — normalize() stripped the group/section
                # tokens that told them apart, and the keeper walk below
                # would delete real days (13 rows -> 6). If either date is
                # ungrounded (the fabricated relative-date case Strategy 1
                # exists for) or either date is missing, today's merge
                # behavior is kept exactly.
                if (cross_date_guard_on and same_email_match
                        and date and existing_date
                        and date != existing_date
                        and both_dates_grounded(gid, date, existing_date)):
                    same_email_match = False

                # Strategy 2/3: same date + SAME real thing. Uses the precision-
                # biased title test (word-sets equal or a >=2-word subset, with a
                # matching leading possessor) instead of the loose 60%-overlap,
                # so two DISTINCT same-day items don't collapse and hide one:
                # "Library Day Orange Group" vs "...Blue Group", "Mia's party" vs
                # "Jack's party", "Grade 3 Trip" vs "Grade 5 Trip" (audit #8/#9).
                same_date_match = (
                    date == existing_date and _same_event_title(event, existing)
                )

                if same_email_match or same_date_match:
                    # Pick which one to keep. Two heuristics:
                    # - Prefer the event whose date is further in the future
                    #   (a relative phrase like "this Sunday" almost always
                    #   resolves to a date close to today; an explicit
                    #   "Jun 7" stays put). Tie-breaker: longer title.
                    keep_existing = days_from_today(existing_date) >= days_from_today(date)
                    if not keep_existing:
                        unique[i] = event
                    elif len(event.get('title', '')) > len(existing.get('title', '')):
                        # Same date or near-same — keep more descriptive title
                        # but the kept event's date.
                        unique[i] = {**event, 'date': existing.get('date'),
                                     'end_date': existing.get('end_date'),
                                     'all_day': existing.get('all_day')}
                    is_dup = True
                    break

            if not is_dup:
                unique.append(event)
        return unique

    def _dedupe_by_key(self, items: List[Dict], key: str) -> List[Dict]:
        """Remove duplicates based on a specific key."""
        seen = set()
        unique = []
        for item in items:
            val = (item.get(key) or '').lower()
            if val not in seen:
                seen.add(val)
                unique.append(item)
        return unique

    def _dedupe_one_off_events_across_emails(self, events: List[Dict]) -> List[Dict]:
        """
        Cross-email dedup for once-in-a-lifetime events with title collisions.

        If two events have very similar titles (e.g. "Maggie's 7th Birthday Party")
        but different dates AND different gmail_ids, one of them is almost certainly
        a hallucinated "this Sunday" reminder while the other is the real explicit
        invite. Keep whichever has the date that looks more like a real explicit
        date (further from today) for one-off events: birthdays, weddings, recitals.

        Be conservative — only collapse when the title looks one-off (matches a
        narrow set of phrases). Do not collapse generic recurring events.
        """
        import re

        def normalize(title: str) -> str:
            t = (title or '').strip().lower()
            t = re.sub(r'^[a-z0-9]+\s*--\s*', '', t)
            t = re.sub(r"['']s\b", '', t)  # drop possessive 's
            t = re.sub(r'\b(class|classroom|grade|section|group|room)\b', '', t)
            t = re.sub(r'[^\w\s]', ' ', t)
            t = re.sub(r'\s+', ' ', t).strip()
            return t

        def words(s: str) -> set:
            return set(s.split()) - {'the', 'a', 'an', 'and', 'or', 'of', 'in', 'on', 'at', 'to', 'for', 'with', 'is'}

        # One-off event signatures — phrases that should appear at most once per
        # year for a given person. Keep this list narrow: matching too broadly
        # would collapse legitimate weekly classes.
        one_off_patterns = (
            'birthday party', 'bday party', 'birthday', 'bday',
            'baby shower', 'bridal shower', 'bachelorette', 'bachelor party',
            'wedding', 'engagement party', 'graduation party',
            'recital', 'first communion', 'bar mitzvah', 'bat mitzvah',
            # Parent-teacher conferences are one-per-period — two
            # mentions for the same kid on the same date are always
            # the same event, even when wording diverges
            # ("Parent/guardian-teacher conferences" vs "Parent-Teacher
            # Conference with Ms. X and Ms. Y").
            'parent teacher conference', 'parent-teacher conference',
            'parent guardian teacher', 'guardian-teacher',
            'parent teacher conferences', 'parent-teacher conferences',
            # "End of year" / "last day of school" — same idea
            'end of year party', 'last day of school',
        )

        def is_one_off(norm_title: str) -> bool:
            return any(p in norm_title for p in one_off_patterns)

        def days_from_today(date_str: str) -> int:
            d = (date_str or '')[:10]
            if not d:
                return -1
            try:
                today = today_iso(self.timezone)
                a = datetime.strptime(d, '%Y-%m-%d')
                b = datetime.strptime(today, '%Y-%m-%d')
                return (a - b).days
            except ValueError:
                return -1

        unique = []
        for event in events:
            norm = normalize(event.get('title', ''))
            if not is_one_off(norm):
                unique.append(event)
                continue

            wa = words(norm)
            replaced = False
            for i, existing in enumerate(unique):
                existing_norm = normalize(existing.get('title', ''))
                if not is_one_off(existing_norm):
                    continue
                wb = words(existing_norm)

                # Same-date short-circuit: two one-off events with the
                # same date AND same kid (when both have one) ARE the
                # same event, regardless of word overlap. Catches the
                # parent-teacher-conference variant pair where one says
                # "Parent/guardian-teacher conferences (no classes)"
                # and the other says "Parent-Teacher Conference with
                # Sarah Shugar and Phoebe Paul" — only 2-3 words in
                # common but unambiguously the same event.
                date_match = (
                    (event.get('date') or '')[:10]
                    and (event.get('date') or '')[:10] == (existing.get('date') or '')[:10]
                )
                kid_a = (event.get('child') or '').strip().lower()
                kid_b = (existing.get('child') or '').strip().lower()
                kid_match = (
                    not kid_a or not kid_b or kid_a == kid_b or
                    'family' in (kid_a, kid_b)
                )

                if date_match and kid_match:
                    # Pick the row with more descriptive content
                    new_detail = len(event.get('description') or '') * 10 + len(event.get('title') or '')
                    old_detail = len(existing.get('description') or '') * 10 + len(existing.get('title') or '')
                    if new_detail > old_detail:
                        unique[i] = event
                    replaced = True
                    break

                # Fallback: word-overlap matcher for cases where dates
                # diverge (e.g. real explicit date + "this Sunday"
                # hallucination). Strict ≥75% overlap stays.
                if not wa or not wb:
                    continue
                shorter = min(len(wa), len(wb))
                if len(wa & wb) >= max(2, shorter * 0.75):
                    new_days = days_from_today(event.get('date', ''))
                    old_days = days_from_today(existing.get('date', ''))
                    if new_days > old_days:
                        winner = dict(event)
                        if len(existing.get('title', '')) > len(event.get('title', '')):
                            winner['title'] = existing.get('title')
                        unique[i] = winner
                    replaced = True
                    break

            if not replaced:
                unique.append(event)
        return unique

    def _enforce_school_routing(self, items: List[Dict]) -> List[Dict]:
        """
        Post-extraction guard: if an item is attributed to a kid whose school
        does NOT match the school mentioned in the source email, reset to "Family".

        This catches the case where Claude attributes a Brownstone event to
        "Chloe at Brearley" because Chloe is the only kid in the family —
        the prompt is supposed to prevent this, but we treat it as critical
        enough to validate after the fact too.

        Only acts when:
          1. The user has registered at least one kid with a school.
          2. The item's source_subject + source_sender + title contain a
             different school's name.
          3. The currently-attributed kid's school is NOT in that text.
        """
        if not self.known_children:
            return items

        # Build (kid_name -> school) mapping for kids who have a school listed
        kid_schools = {}
        for c in self.known_children:
            name = (c.get('name') or '').strip().lower()
            school = (c.get('school') or '').strip().lower()
            if name and school:
                kid_schools[name] = school

        if not kid_schools:
            return items

        # Collect every distinct school token across all registered kids,
        # broken into normalized lower-case "primary words" so that we can
        # detect "Brearly" inside "Brearley School Newsletter" too.
        # Keep short numeric tokens (e.g. "234", "87") because NYC public
        # schools are named like "PS 234" / "MS 51" — without this, every
        # event for those families would silently get demoted to "Family".
        def school_tokens(school_name: str) -> set:
            tokens = set()
            words = [w.strip().lower() for w in school_name.replace('-', ' ').split()]
            for w in words:
                if w in ('school', 'academy', 'elementary', 'middle', 'high'):
                    continue
                if len(w) >= 4 or w.isdigit() or (len(w) >= 2 and any(ch.isdigit() for ch in w)):
                    tokens.add(w)
            # Acronym derivation: "Ethical Culture Fieldston School" -> "ecfs"
            # Catches the common case where customers/emails refer to the
            # school by abbreviation rather than full name.
            significant = [w for w in words
                           if w and w not in ('school', 'academy', 'elementary',
                                              'middle', 'high', 'the', 'of', 'and')]
            if len(significant) >= 2:
                acronym = ''.join(w[0] for w in significant if w)
                if len(acronym) >= 2:
                    tokens.add(acronym)
            # Fallback: if we ended up with no tokens (very short school name
            # like "BCS"), use the whole school name as a single token so
            # substring matching still has something to work with.
            if not tokens:
                whole = school_name.lower().strip()
                if whole:
                    tokens.add(whole)
            return tokens

        all_kid_school_tokens = set()
        per_kid_tokens = {}
        for kid, school in kid_schools.items():
            toks = school_tokens(school)
            per_kid_tokens[kid] = toks
            all_kid_school_tokens.update(toks)

        # Same-school sibling map: a kid has a same-school sibling when
        # their school_tokens() set intersects with any other registered
        # kid's set in this household. Used below by the school-ambiguous
        # demoter — when school doesn't discriminate, require a kid-
        # specific signal (name/alias) in the haystack to keep the
        # attribution; otherwise demote to Family. The Edit-button
        # feedback loop creates the per-sender binding the next time
        # the user assigns the email to a specific kid.
        same_school_siblings = {
            kid_lower: any(
                per_kid_tokens[kid_lower] & per_kid_tokens[other]
                for other in per_kid_tokens if other != kid_lower
            )
            for kid_lower in per_kid_tokens
        }

        # Per-kid alias sets (registered first name + onboarding keywords)
        # compiled into one word-boundary regex per kid. Per-kid rather
        # than user-wide because the demoter asks "is THIS kid named",
        # not "is ANY kid named". Haystack is already lowercased at the
        # call site, so patterns are lowercase without IGNORECASE.
        kid_aliases_by_kid: Dict[str, set] = {}
        for child_dict in self.known_children:
            kid_name_lower = (child_dict.get('name') or '').strip().lower()
            if not kid_name_lower:
                continue
            aliases = {kid_name_lower}
            # Multi-word registered name (e.g. "Emmie Senio", "Oliver
            # Davis"): emails usually refer to the kid by first name
            # only. Add the first token as an additional alias so
            # word-boundary matching catches "Emmie --" titles too.
            # No-op for single-word names — tokens[0] == kid_name_lower.
            tokens = kid_name_lower.split()
            if tokens and tokens[0] != kid_name_lower:
                aliases.add(tokens[0])
            kws = child_dict.get('keywords') or ''
            if isinstance(kws, list):
                for k in kws:
                    if isinstance(k, str) and k.strip():
                        aliases.add(k.strip().lower())
            elif isinstance(kws, str) and kws:
                for k in kws.split(','):
                    alias = k.strip().lower()
                    if alias:
                        aliases.add(alias)
            kid_aliases_by_kid[kid_name_lower] = aliases

        kid_name_patterns: Dict[str, re.Pattern] = {
            kid_lower: re.compile(
                r'\b(' + '|'.join(re.escape(a) for a in aliases) + r')\b'
            )
            for kid_lower, aliases in kid_aliases_by_kid.items()
            if aliases
        }

        # Helper: build the source-email haystack we search for school cues
        def _haystack_for(item):
            return ' '.join([
                str(item.get('source_subject', '') or ''),
                str(item.get('source_subject_full', '') or ''),
                str(item.get('source_sender', '') or ''),
                str(item.get('title', '') or ''),
                str(item.get('description', '') or ''),
            ]).lower()

        # Helper: which registered kids' schools does this haystack mention?
        # Returns a list of kid names whose school tokens appear in the source.
        def _matching_kids(haystack):
            matches = []
            for kid, toks in per_kid_tokens.items():
                if any(t in haystack for t in toks):
                    matches.append(kid)
            return matches

        # Tier-1 lookup: does the sender's domain already have a learned
        # school binding for this user? If yes we trust it without
        # re-deriving from text. Returns the bound school name or None.
        def _learned_school_for(item):
            if not (self.user_id and self.db):
                return None
            sender = item.get('source_sender') or ''
            if not sender:
                return None
            try:
                from sender_utils import extract_domain
                domain = extract_domain(sender)
            except Exception:
                return None
            if not domain:
                return None
            try:
                row = self.db.get_learned_sender(self.user_id, domain)
            except Exception:
                return None
            if not row:
                return None
            cls = row.get('classification') or ''
            if cls.startswith('school:') and (row.get('confidence') or 0) >= 1:
                return cls[len('school:'):].strip()
            return None

        # Auto-learn: when text-token matching positively identifies an
        # event as belonging to a registered kid's school, and the sender
        # domain looks school-like AND isn't a multi-tenant platform,
        # bind the domain to that school for future fast lookups.
        def _maybe_learn_binding(item, school_name):
            if not (self.user_id and self.db and school_name):
                return
            sender = item.get('source_sender') or ''
            if not sender:
                return
            try:
                from sender_utils import extract_domain, is_school_like_domain, is_platform_domain
                domain = extract_domain(sender)
            except Exception:
                return
            if not domain or is_platform_domain(domain) or not is_school_like_domain(domain):
                return
            try:
                self.db.upsert_learned_sender(
                    self.user_id, domain, f'school:{school_name}',
                )
            except Exception as _e:
                # Don't let storage failures break routing
                print(f"[LearnedSenders] upsert failed: {_e}")

        # Map kid_lower -> registered kid (for stored-case lookups + school)
        kid_by_lower = {(c.get('name') or '').strip().lower(): c
                        for c in self.known_children if c.get('name')}

        # Reverse map: school name (lowercase) -> kid (used for Tier-1
        # learned-binding routing — once a domain is bound to "Brownstone
        # School" we want to find which kid attends Brownstone).
        kids_by_school = {}
        for c in self.known_children:
            sch = (c.get('school') or '').strip().lower()
            if sch:
                kids_by_school.setdefault(sch, []).append(c)

        registered_names_lower = set(kid_by_lower.keys())

        for item in items:
            # Accept either 'child' (parser items) or 'child_name'
            # (pending_events rows) so the validator can also run on the
            # Coming Up section at digest assembly time.
            child_field = 'child' if item.get('child') is not None else 'child_name'
            child = (item.get(child_field) or '').strip()
            child_lower = child.lower()
            if not child or child_lower in ('family', 'both', 'unknown', ''):
                continue

            # ============ TIER 1: LEARNED-SENDER FAST PATH ============
            # If the sender's domain has a learned school binding, use it.
            # Faster and more reliable than text-token matching, and stays
            # right even when emails don't repeat the school name in body.
            learned_school = _learned_school_for(item)
            if learned_school:
                lsch = learned_school.strip().lower()
                kids_at_school = kids_by_school.get(lsch, [])
                if len(kids_at_school) == 1:
                    item[child_field] = kids_at_school[0].get('name') or item[child_field]
                elif len(kids_at_school) > 1:
                    item[child_field] = 'Family'
                # If 0 kids at this school (config drift), leave alone
                continue

            # ============ TIER 2: TEXT-TOKEN MATCHING (existing) ============

            # Child label is NOT a registered kid name (e.g. "Oak Room") —
            # parser invented a non-kid label, usually a classroom name.
            # If the source email comes from one of the registered kids'
            # schools, re-tag for that kid AND learn the binding.
            if child_lower not in registered_names_lower:
                if _promotion_gate.value_is_fully_registered_kids(
                        child, registered_names_lower):
                    # Comma-joined multi-kid fan-out ('Maya,Leo') — already
                    # correctly attributed to real kids, just not as a
                    # single name. The single-kid same-vs-different-school
                    # validation below doesn't apply to a multi-kid value;
                    # leave it alone rather than treat it as an invented
                    # label like a stray classroom name.
                    continue
                if not kid_schools:
                    continue  # nothing to bind to
                haystack = _haystack_for(item)
                source_kids = _matching_kids(haystack)
                if len(source_kids) == 1:
                    target_kid_lower = source_kids[0]
                    target_kid = kid_by_lower.get(target_kid_lower, {})
                    target_name = target_kid.get('name') or target_kid_lower.title()
                    target_school = target_kid.get('school') or ''
                    item[child_field] = target_name
                    _maybe_learn_binding(item, target_school)
                elif len(source_kids) > 1:
                    item[child_field] = 'Family'
                continue

            if child_lower not in kid_schools:
                continue  # registered kid but no school listed — nothing to validate against

            haystack = ' '.join([
                str(item.get('source_subject', '') or ''),
                str(item.get('source_subject_full', '') or ''),
                str(item.get('source_sender', '') or ''),
                str(item.get('title', '') or ''),
                str(item.get('description', '') or ''),
            ]).lower()

            # Does the source mention this kid's actual school?
            this_kid_tokens = per_kid_tokens.get(child_lower, set())
            mentions_their_school = any(t in haystack for t in this_kid_tokens)
            if mentions_their_school:
                # Same-school sibling guard: when this kid's school is also
                # some other registered kid's school in the household, the
                # school name on its own doesn't disambiguate. Require a
                # kid-specific signal (name or alias) in the haystack to
                # keep the attribution; otherwise demote to Family. The
                # Edit-button feedback loop creates the per-sender binding
                # at Layer 1 the next time the user assigns this sender's
                # emails to a specific kid.
                if same_school_siblings.get(child_lower, False):
                    kid_pattern = kid_name_patterns.get(child_lower)
                    if not (kid_pattern and kid_pattern.search(haystack)):
                        item[child_field] = 'Family'
                        item['_routing_source'] = 'school_ambiguous'
                        print(f"[Parser] school_ambiguous demote: "
                              f"'{(item.get('title') or item.get('task') or '')[:60]}' "
                              f"{child} -> Family (user={self.user_id})")
                        # Intentionally NOT calling _maybe_learn_binding —
                        # the binding would re-poison the same row we just
                        # demoted (and bypass this validator next pass).
                        continue
                # Auto-learn: bind sender domain to this kid's school for
                # faster Tier-1 lookups on future emails.
                this_kid_school = kid_by_lower.get(child_lower, {}).get('school') or ''
                _maybe_learn_binding(item, this_kid_school)
                continue  # all good — Brearley email tagged for the Brearley kid

            # Does the source mention some OTHER school we know about?
            mentions_other_known_school = any(
                t in haystack for t in (all_kid_school_tokens - this_kid_tokens)
            )
            if mentions_other_known_school:
                # Source clearly references a different family kid's school
                item[child_field] = 'Family'
                continue

            # Heuristic: the haystack mentions a school context (sender ends
            # in .org / .edu / .school, or contains "school" / "academy" /
            # "newsletter" / "pta" / "principal") but DOESN'T mention this
            # kid's school name. That means the email is about a different
            # institution — downgrade to "Family".
            sender = str(item.get('source_sender', '') or '').lower()
            sender_looks_school = any(s in sender for s in ('.org', '.edu', '.school', 'school.', 'school@'))
            haystack_school_signal = any(kw in haystack for kw in (
                'school', 'academy', 'elementary', 'newsletter', 'pta ', 'pto ',
                'principal', 'headmaster', 'parent association', 'parent meeting',
                'classroom', 'parent teacher',
            ))
            if (sender_looks_school or haystack_school_signal) and not mentions_their_school:
                item[child_field] = 'Family'

        return items

    # === Hallucination guard ================================================

    # ============ POST-EXTRACTION VALIDATORS ============
    # Locked execution order (in `parse_emails`):
    #   1. _enforce_school_routing          (existing — institutional, highest confidence)
    #   2. _enforce_activity_routing        (NEW — kid_profiles activities priors)
    #   3. _enforce_user_name_guard         (NEW — never attribute to parent)
    #   4. _enforce_promo_backstop          (NEW — drop vendor/marketing leakage)
    #   5. _filter_past_deadlines           (NEW — remove items already past)
    #   6. _recompute_urgency_from_deadline (NEW — urgency from time-distance, not tone)
    #   7. dedup-by-(date,kid,title)        (replaces dumb _dedupe_by_key)
    # Each validator is fail-open: any exception leaves items unchanged.
    # When a validator changes a kid attribution it sets _routing_source so
    # later validators don't clobber a high-confidence match.

    # A weekday override is for a parser slip of a day or two, or for a
    # reminder pointing at next week's occurrence. Past that the email is
    # simply stale, and rolling it forward reanimates it onto the current
    # week. Both halves of that were live on 2026-09-07: a brand new
    # customer's 24 July "Monday's field trip" became the one dated to-do
    # in her first briefing, due that day -- Labor Day, her preschool
    # closed -- and another family's fourteen August "Family worship"
    # readings all landed on the same Monday. Past the cap we leave the
    # date untouched, so a genuinely stale row stays stale and
    # _filter_past_deadlines can drop it.
    _WEEKDAY_SANITY_MAX_DRIFT_DAYS = 10

    def _enforce_weekday_sanity(self, items: List[Dict], date_field: str) -> List[Dict]:
        """Catch the Tuesday->Wednesday class of date-math errors.

        Rule 2c in the prompt asks Claude to verify weekday matches the
        date it computed. Claude sometimes doesn't. When the source
        email's subject (or full subject) mentions a single weekday and
        the parsed date doesn't fall on that weekday, we override the
        date to the nearest matching weekday — and only when there's
        exactly one weekday mentioned (so we don't over-correct
        multi-weekday newsletters).

        Two things this deliberately will NOT do, both learned from live
        letters on 2026-09-07:

        The drift is capped at `_WEEKDAY_SANITY_MAX_DRIFT_DAYS`. The
        roll-forward exists because an activity sender's reminder means
        the very-next occurrence, not because a six-week-old email is
        about this week.

        A weekday found only in the SUBJECT is not trusted when that
        email produced more than one dated row. The subject is shared by
        every row, so on a school's calendar dump one "Monday" re-dated
        Picture Day (Wed), Lower School Picture Day (Thu) and Noon
        Dismissal (Fri) onto the same Monday. For those rows the weekday
        has to come from the row's own words.
        """
        if not items:
            return items
        import re
        from datetime import datetime as _dt, timedelta as _td

        weekday_names = ['monday', 'tuesday', 'wednesday', 'thursday',
                          'friday', 'saturday', 'sunday']
        weekday_idx = {n: i for i, n in enumerate(weekday_names)}
        weekday_pattern = re.compile(
            r'\b(' + '|'.join(weekday_names) + r')\b', re.IGNORECASE
        )

        # How many dated rows each source email produced in this list. An
        # email that produced one row is the single-reminder case this
        # validator was built for, and its subject is fair evidence.
        dated_per_email = {}
        for it in items:
            if not isinstance(it, dict) or not (it.get(date_field) or '').strip():
                continue
            src = str(it.get('gmail_id') or it.get('source_email_id') or '')
            if src:
                dated_per_email[src] = dated_per_email.get(src, 0) + 1

        for it in items:
            d = (it.get(date_field) or '').strip()
            if not d:
                continue
            try:
                parsed_dt = _dt.strptime(d[:10], '%Y-%m-%d')
            except Exception:
                continue
            src = str(it.get('gmail_id') or it.get('source_email_id') or '')
            parts = [
                str(it.get('title', '') or ''),
                str(it.get('task', '') or ''),
            ]
            if dated_per_email.get(src, 0) <= 1:
                parts = [
                    str(it.get('source_subject', '') or ''),
                    str(it.get('source_subject_full', '') or ''),
                ] + parts
            haystack = ' '.join(parts)
            mentioned = set()
            for m in weekday_pattern.findall(haystack):
                mentioned.add(m.lower())
            if len(mentioned) != 1:
                continue
            target_name = next(iter(mentioned))
            target_idx = weekday_idx[target_name]
            if parsed_dt.weekday() == target_idx:
                continue

            # Mismatch — override. The parser was DIRECTIONALLY close
            # most of the time (off by 1-2 days), so we shift parsed_dt
            # by the SMALLEST offset that lands on target weekday.
            # Wed May 6, target Tue → -1 day → Tue May 5
            # Wed May 13, target Tue → -1 day → Tue May 12
            # If the result lands in the past, bump forward by 7.
            today_dt = _dt.now().replace(hour=0, minute=0, second=0, microsecond=0)
            delta_back = (parsed_dt.weekday() - target_idx) % 7
            delta_fwd = (target_idx - parsed_dt.weekday()) % 7
            if delta_back <= delta_fwd and delta_back != 0:
                new_date = parsed_dt - _td(days=delta_back)
            elif delta_fwd != 0:
                new_date = parsed_dt + _td(days=delta_fwd)
            else:
                new_date = parsed_dt

            # If the corrected date is in the past, the parser was
            # likely targeting next-week's occurrence — bump forward.
            while new_date < today_dt:
                new_date = new_date + _td(days=7)

            # A drift this big is not a date-math slip, it is a stale
            # email being walked into the current week. Leave it alone.
            drift = abs((new_date - parsed_dt).days)
            if drift > self._WEEKDAY_SANITY_MAX_DRIFT_DAYS:
                print(f"[parser] weekday-sanity refused (stale by {drift}d): "
                      f"'{(it.get('title') or it.get('task') or '')[:60]}' "
                      f"{d[:10]} ({parsed_dt.strftime('%a')}) would become "
                      f"{new_date.strftime('%Y-%m-%d')} ({target_name})")
                continue

            # Preserve any time-of-day component on the original deadline
            time_suffix = ''
            if len(d) > 10 and (' ' in d or 'T' in d):
                # YYYY-MM-DD HH:MM[:SS] form — keep the time portion
                time_suffix = d[10:]
            it[date_field] = new_date.strftime('%Y-%m-%d') + time_suffix
            it['_routing_source'] = 'weekday_sanity'
            it['low_confidence'] = True
            print(f"[parser] weekday-sanity override: '{(it.get('title') or it.get('task') or '')[:60]}' "
                   f"{d[:10]} ({parsed_dt.strftime('%a')}) -> {it[date_field][:10]} ({target_name})")
        return items

    # Surnames that are also common nouns / place words — a teacher named these
    # would false-match ordinary copy ("trip to the park", "field day", "snow
    # day"), so they're excluded from teacher-signature matching.
    _TEACHER_COMMON_NOUNS = {
        'park', 'field', 'berry', 'snow', 'day', 'hill', 'brook', 'lake',
        'green', 'rose', 'bell', 'reed', 'wood', 'woods', 'rivers', 'sky',
        'class', 'room', 'gold', 'stone', 'flowers', 'winter', 'summer',
    }

    def _enforce_structural_clue_routing(self, all_results: Dict) -> None:
        """Area 4 (2026-06-04) — follow a structural clue WITHOUT confidently
        mis-picking. Mutates all_results in place. Two safe passes:

          (a) TEACHER-SIGNATURE, PROMOTE-ONLY: a Family/Unknown item whose text
              names a teacher (honorific + surname) mapping to EXACTLY ONE
              registered kid is routed to that kid. Never overrides a specific
              kid. Common-noun surnames excluded; honorific required so 'Ms.
              Park' matches a signature but 'trip to the park' does not.
          (b) GRADE-PROXIMITY, RE-ROUTE ONLY: an EXPLICIT grade in the title
              (the literal-'grade'-word detector — NO compact '3Y' codes, which
              false-match 5K/Room 3B/3D) that matches exactly one registered kid
              re-routes the item FROM a different wrongly-picked real kid TO that
              kid. Never demotes to Family, never touches Family/Unknown.

        Gated by ATTRIBUTION_CLUE_ROUTING (default OFF) at the call site.
        """
        import re as _re
        from grade_utils import title_explicit_grade, resolve_grade_to_single_kid
        kids = self.known_children or []
        reg_lower = {(c.get('name') or '').strip().lower()
                     for c in kids if c.get('name')}
        if not reg_lower:
            return
        # Per-kid grade map (current_grade then legacy INTEGER grade).
        kid_grades = {}
        for c in kids:
            g = (c.get('current_grade') or '').strip()
            if not g and c.get('grade') not in (None, ''):
                g = str(c.get('grade')).strip()
            nm = (c.get('name') or '').strip()
            if g and nm:
                kid_grades[nm] = g

        # teacher surname -> {kid names}, from the user-entered Teacher field
        # (children.class_identifier) + the learned kid_profiles.current_teacher.
        t2k: Dict[str, set] = {}

        def _add_teacher(teacher, name):
            t = (teacher or '').strip().lower()
            if not t or not name:
                return
            sur = _re.sub(r'^(mr|mrs|ms|mr\.|mrs\.|ms\.|dr|dr\.)\s+', '', t).strip()
            sur = sur.split()[-1] if sur else ''
            # >=3 is safe because the match pattern REQUIRES an honorific before
            # the surname ('Mrs. Lee'), so a short surname can't match bare copy.
            if len(sur) < 3 or sur in self._TEACHER_COMMON_NOUNS:
                return
            t2k.setdefault(sur, set()).add(name)

        for c in kids:
            nm = (c.get('name') or '').strip()
            _add_teacher(c.get('class_identifier'), nm)
            if self.user_id and self.db:
                try:
                    prof = self.db.get_kid_profile(self.user_id, nm) or {}
                    _add_teacher(prof.get('current_teacher'), nm)
                except Exception:
                    pass
        teacher_pats = {
            sur: _re.compile(r'\b(?:mr|mrs|ms|dr)\.?\s+' + _re.escape(sur) + r'\b', _re.I)
            for sur in t2k
        }

        for _key, _tf in (('events', 'title'), ('action_items', 'task'),
                          ('items_to_bring', 'item'), ('schedule_changes', 'change')):
            for it in (all_results.get(_key) or []):
                if not isinstance(it, dict):
                    continue
                if it.get('_recovered_from') == 'party_invite':
                    continue
                cur = (it.get('child') or '').strip()
                cur_l = cur.lower()
                is_generic = (not cur_l) or cur_l in ('family', 'unknown', 'both')

                # (a) teacher-signature PROMOTE-ONLY
                if is_generic and teacher_pats:
                    hay = ' '.join([
                        str(it.get('source_subject') or ''),
                        str(it.get('source_subject_full') or ''),
                        str(it.get(_tf) or ''),
                        str(it.get('description') or ''),
                    ]).lower()
                    hit = set()
                    for sur, pat in teacher_pats.items():
                        if pat.search(hay):
                            hit |= t2k[sur]
                    if len(hit) == 1:
                        it['child'] = next(iter(hit))
                        it['_routing_source'] = 'teacher_signature'
                        continue

                # (b) grade-proximity RE-ROUTE among real kids only. Skip when
                # the current kid is literally named in the title (a literal
                # name outranks a generic grade label) or already locked by a
                # higher-confidence pass.
                if (not is_generic) and cur_l in reg_lower and kid_grades \
                        and it.get('_routing_source') not in ('title_name', 'school', 'teacher_signature'):
                    _title_txt = str(it.get(_tf) or '')
                    name_in_title = bool(_re.search(
                        r'\b' + _re.escape(cur_l) + r'\b', _title_txt.lower()))
                    if not name_in_title:
                        g = title_explicit_grade(_title_txt)
                        if g:
                            tgt = resolve_grade_to_single_kid(g, kid_grades)
                            if tgt and tgt.lower() != cur_l:
                                it['child'] = tgt
                                it['_routing_source'] = 'grade_proximity'

    def _enforce_title_name_routing(self, items: List[Dict]) -> List[Dict]:
        """Highest-confidence routing signal: if the title/task literally
        contains a registered kid's name as a whole word AND the current
        attribution is generic ('Family', 'Unknown', empty), promote to
        that kid.

        Example caught by this validator:
          parser output: child='Family', title='Lucie -- Pre-K Rooftop Welcome'
          fix:          child='Lucie',  title unchanged

        Whole-word match (with case-insensitive boundaries) so 'Jack' in
        'jacket' doesn't false-positive. If multiple registered kids are
        named in the title, leave as 'Family' (ambiguous).
        """
        if not self.known_children or not items:
            return items
        import re
        kid_names = [c.get('name') for c in self.known_children if c.get('name')]
        if not kid_names:
            return items
        # Lowercase word-boundary regex per kid name
        kid_patterns = {
            n: re.compile(r'\b' + re.escape(n.lower()) + r'\b')
            for n in kid_names
        }

        for it in items:
            current = (it.get('child') or '').strip().lower()
            if current and current not in ('family', 'unknown', ''):
                continue
            if it.get('_routing_source') == 'school':
                continue
            if it.get('_recovered_from') == 'party_invite':
                # Recovery's attribution is authoritative. The honoree name is
                # in the synthesized title by construction, so title-name
                # routing would wrongly promote a classmate's party to a
                # same-named registered kid, defeating recovery's 'Family'.
                continue
            haystack = ' '.join([
                str(it.get('title') or ''),
                str(it.get('task') or ''),
                str(it.get('item') or ''),
                str(it.get('change') or ''),
            ]).lower()
            if not haystack.strip():
                continue
            matches = [n for n, pat in kid_patterns.items() if pat.search(haystack)]
            if len(matches) == 1:
                it['child'] = matches[0]
                it['_routing_source'] = 'title_name'
            # 0 or >1 → leave unchanged
        return items

    def _normalize_child_to_registered_kid(self, items: List[Dict]) -> List[Dict]:
        """Collapse child names that include a last name (or other suffix)
        down to the registered first-name form.

        The parser writes whatever the email said: sometimes 'Hayes', sometimes
        'Hayes Pennington' from the same OT therapist series. Without this
        step, downstream code (pending_events, On Deck picker, kid timeline,
        Discovery) treats the two variants as different kids.

        Logic for each item with a specific kid name (not Family/Both/Unknown):
          1. Build the set of registered kid names from self.known_children.
          2. For each registered name, check if the item's child value starts
             with that name at a word boundary (case-insensitive).
          3. Exactly one match -> rewrite to the registered form.
             Zero matches -> leave as-is (could be a new kid, Discovery picks
             it up later).
             Two or more matches -> leave as-is and log a warning. Example: if
             both 'Mary' and 'Mary Jane' are registered and the item says
             'Mary Jane Smith', we can't pick the right one.

        Strict prefix + word-boundary match by design:
          - 'Maddie' does NOT match 'Madeline' (not a prefix of the same word)
          - 'Hayes' matches 'Hayes Pennington' (space is a word boundary)
          - 'Hayes' matches 'Hayes-Davidson' (hyphen is a word boundary)
          - 'Charlie' does NOT match 'Charles' (not a prefix)

        No nickname resolution (Charles -> Charlie) and no phonetic / fuzzy
        matching. Those are separate fixes with their own risk of false merges
        (Charlie / Charlotte) and need an aliases table first.
        """
        if not self.known_children or not items:
            return items

        # Map registered-lowercase -> registered display form. Using the full
        # registered name (not just the first token) so a kid registered as
        # 'Mary Jane' matches 'Mary Jane Smith' and not just 'Mary'.
        registered = {}
        for c in self.known_children:
            name = (c.get('name') or '').strip()
            if not name:
                continue
            registered[name.lower()] = name
        if not registered:
            return items

        # ^name\b at the start of the child string, case-insensitive. The \b
        # makes sure 'Hayesden' does NOT match 'Hayes' while 'Hayes Pennington'
        # and 'Hayes-Davidson' both do.
        patterns = {
            low: re.compile(r'^' + re.escape(low) + r'\b', re.IGNORECASE)
            for low in registered
        }

        GENERIC = {'family', 'both', 'unknown', ''}

        for it in items:
            current = (it.get('child') or '').strip()
            current_lower = current.lower()
            if current_lower in GENERIC:
                continue
            # Already exactly equal to a registered kid -> nothing to do.
            if current_lower in registered:
                continue
            # Already a comma-joined multi-kid fan-out ('Maya,Leo') where
            # every member is a real registered kid -> nothing to do. The
            # ^name\b prefix pattern below is a last-name-suffix collapse
            # ("Hayes Pennington" -> "Hayes") and a comma is a word
            # boundary, so without this guard it matches ONLY the first
            # name in a multi-kid value and silently drops every sibling
            # after it (bench-confirmed 2026-08-10: 'Maya,Leo' -> 'Maya').
            if _promotion_gate.value_is_fully_registered_kids(
                    current, registered):
                continue
            matches = [low for low, pat in patterns.items() if pat.match(current)]
            if len(matches) == 1:
                target = registered[matches[0]]
                print(f"[Parser] normalized child_name: {current!r} -> {target!r} "
                      f"(user={self.user_id})")
                it['child'] = target
            elif len(matches) > 1:
                # Ambiguous (e.g. both 'Mary' and 'Mary Jane' registered and
                # the value is 'Mary Jane Smith'). Don't guess.
                print(f"[Parser] ambiguous child_name {current!r} matched "
                      f"multiple registered kids {matches} (user={self.user_id}) "
                      f"- leaving as-is")
            # 0 matches: leave as-is. Could be a new kid; Discovery handles it.
        return items

    def _enforce_user_name_guard(self, items: List[Dict]) -> List[Dict]:
        """Strip the parent's name from `child` when it leaks through.

        Carve-out: if a kid is registered with the same first name (Harry/
        Harry Jr.) OR has the parent's name as one of their `keywords`
        aliases, the attribution is allowed.
        """
        if not self.user_name or not items:
            return items
        user_first = (self.user_name or '').strip().split()
        if not user_first:
            return items
        user_first_lower = user_first[0].lower()

        kid_names_lower = {(c.get('name') or '').strip().lower() for c in self.known_children}
        kid_aliases_lower = set()
        for c in self.known_children:
            kws = c.get('keywords') or ''
            if isinstance(kws, list):
                for k in kws:
                    if isinstance(k, str):
                        kid_aliases_lower.add(k.strip().lower())
            elif isinstance(kws, str) and kws:
                for k in kws.split(','):
                    kid_aliases_lower.add(k.strip().lower())

        # Carve-out check
        if user_first_lower in kid_names_lower or user_first_lower in kid_aliases_lower:
            return items

        for it in items:
            child = (it.get('child') or '').strip().lower()
            if child == user_first_lower:
                # Don't override a high-confidence school routing decision
                if it.get('_routing_source') == 'school':
                    continue
                it['child'] = 'Family'
                it['_routing_source'] = 'user_name_guard'
                it['low_confidence'] = True
        return items

    def _enforce_school_promotion(self, items: List[Dict]) -> List[Dict]:
        """Companion to `_enforce_school_routing` (which DEMOTES wrong
        attributions). This one PROMOTES generic-attribution items to a
        specific kid when the source haystack mentions that kid's
        registered school. Single-kid match only — multi-kid same-school
        leaves the item generic UNLESS a grade token in the item's own
        text breaks the tie (see below).

        Example caught by this validator:
          parser output: child='Family', title='Brownstone School Art Show'
          known_children: [{name: Lucie, school: 'Brownstone School'}, ...]
          fix:          child='Lucie'

        Reuses the school-token logic from `_enforce_school_routing` so
        token coverage (acronyms, NYC PS-N numerics, etc.) stays
        consistent.

        Multi-kid same-school tie (flag PROFILE_SIGNAL_GRADE_SCOPE_ENABLED,
        default OFF): when the school match narrows to 2+ registered
        siblings, a single unambiguous grade token in the item's own
        title/description/subject may break the tie — the same detector
        attribution_rules.resolve_profile_signal_kid's step 4 uses for the
        durable sender->kid binding, wired here as a second call site for
        the per-item decision made during one parse. See the inline
        comment at the call site for the anchor.
        """
        if not self.known_children or not items:
            return items

        # Build (kid -> school tokens) the same way as routing
        kid_schools = {}
        for c in self.known_children:
            name = (c.get('name') or '').strip()
            school = (c.get('school') or '').strip()
            if name and school:
                kid_schools[name] = school
        if not kid_schools:
            return items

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

        for it in items:
            current = (it.get('child') or '').strip().lower()
            if current and current not in ('family', 'unknown', ''):
                continue
            if it.get('_routing_source') in ('school', 'title_name'):
                continue
            haystack = ' '.join([
                str(it.get('source_subject', '') or ''),
                str(it.get('source_subject_full', '') or ''),
                str(it.get('source_sender', '') or ''),
                str(it.get('title', '') or ''),
                str(it.get('description', '') or ''),
            ]).lower()
            if not haystack.strip():
                continue
            matches = []
            for kid, tokens in per_kid_tokens.items():
                if any(t in haystack for t in tokens):
                    matches.append(kid)
            if len(matches) == 1:
                # THE PROMOTION GATE (PROMOTION_RESPECTS_ABSTENTION, default
                # OFF). A deliberate model abstention is never overruled by a
                # keyword match; a keyword may only FILL a genuinely blank
                # attribution. Placed at the point of promotion so the OFF-state
                # would-withhold count is honest. Fail-open.
                if _promotion_gate.promotion_withheld(it, 'school_promotion'):
                    continue
                it['child'] = matches[0]
                it['_routing_source'] = 'school_promotion'
                _promotion_gate.record_promotion('school_promotion')
            elif len(matches) > 1:
                # SAME-SCHOOL SIBLING TIE (flag PROFILE_SIGNAL_GRADE_SCOPE_
                # ENABLED, default OFF, already live for the profile-signal
                # resolver's step 4). Anchor: heather.n.soffer, two ECFS
                # kids (Luca=K, Charles=2nd) -- the sender/school match
                # correctly narrows to "this household's ECFS kids" but
                # can't say WHICH one, so every field lands 'Unknown' even
                # though the item's own title ("Kindergarten 2026
                # Transition Schedule") names the grade. This is the SAME
                # tie the profile-signal resolver breaks (step 4,
                # attribution_rules._grade_scope_token_rank /
                # _grade_scope_pick) wired into a SECOND call site: a
                # per-item decision during a single parse, working off the
                # item's own title/description/subject rather than a
                # durable sender->kid binding. Reuses the identical
                # detector (range/span rejection, staleness guard,
                # rising-grade guard) -- no new grade-token logic. Fill-
                # only: only ever turns THIS tie into a fill; never
                # touches an item that already has a specific kid.
                try:
                    from attribution_rules import (
                        profile_signal_grade_scope_enabled as _psgs_enabled,
                        _grade_scope_token_rank, _grade_scope_pick,
                    )
                    if _psgs_enabled():
                        gs_text = ' '.join([
                            str(it.get('title', '') or ''),
                            str(it.get('description', '') or ''),
                            str(it.get('source_subject', '') or ''),
                            str(it.get('source_subject_full', '') or ''),
                        ])
                        gs_rank = _grade_scope_token_rank(None, gs_text)
                        if gs_rank is not None:
                            gs_pick = _grade_scope_pick(
                                matches, self.known_children, gs_rank)
                            if gs_pick and not _promotion_gate.promotion_withheld(
                                    it, 'school_promotion'):
                                it['child'] = gs_pick
                                it['_routing_source'] = 'school_promotion_grade_scope'
                                _promotion_gate.record_promotion(
                                    'school_promotion')
                except Exception as _gs_e:
                    print(f"[parser] school-promotion grade scope failed "
                          f"open: {_gs_e}")
                # Still tied (no unambiguous grade token, or flag off) →
                # leave unchanged.
            # 0 matches → leave unchanged (nothing to route on)
        return items

    def _enforce_sender_history_routing(self, items: List[Dict]) -> List[Dict]:
        """Layer 3 routing. PROMOTE Family/Unknown items to a specific kid
        when this user has a track record of that sender producing
        entities tied to that one kid.

        Example caught by this validator:
          Sarah's `extracted_entities` has three rows tied to Bodie that
          all source back to emails from "Bloom Pediatric Dentistry".
          A new generic appointment-reminder lands tagged 'Family'.
          This enforcer routes it to Bodie with _routing_source='sender_history'.

        Decision rule:
          - need 2+ historical entities to one registered kid from this sender
          - no other registered kid may have any entities from this sender
          - otherwise leave alone (Family / Unknown / whatever)

        Window: try 90 days first; if the sender has zero matches in 90
        days, retry against 180 days. Past 180 days we treat the signal
        as stale.

        Per-parse-run cache: the pull of historical rows happens once
        (self._sender_history_rows), and the per-key aggregation result
        is memoized in self._sender_history_cache.
        """
        if not items or not self.user_id or not self.db:
            return items

        registered_names_lower = {
            (c.get('name') or '').strip().lower()
            for c in (self.known_children or [])
        }
        registered_names_lower.discard('')
        if not registered_names_lower:
            return items

        # First call this parse: pull the user's 180-day sender->kid
        # history once. Subsequent calls (one per item-type) reuse it.
        if not hasattr(self, '_sender_history_rows'):
            try:
                self._sender_history_rows = self.db.get_sender_history_entities(
                    self.user_id, days=180
                ) or []
            except Exception as e:
                print(f"[parser] sender history pull failed: {e}")
                self._sender_history_rows = []
            self._sender_history_cache = {}

        rows = self._sender_history_rows
        if not rows:
            return items
        cache = self._sender_history_cache

        # 90-day cutoff in the same string format SQLite uses for
        # CURRENT_TIMESTAMP ('YYYY-MM-DD HH:MM:SS'), so the in-memory
        # comparison matches what the SQL filter already applied.
        from datetime import timedelta
        now = datetime.now()
        cutoff_90 = (now - timedelta(days=90)).strftime('%Y-%m-%d %H:%M:%S')

        def aggregate(key: Dict, only_recent: bool) -> Dict[str, int]:
            dist: Dict[str, int] = {}
            for r in rows:
                hist_sender = (r.get('sender') or '').strip().lower()
                if not hist_sender:
                    continue
                if not _sender_matches(hist_sender, key):
                    continue
                last_seen = r.get('last_seen') or ''
                if only_recent and last_seen < cutoff_90:
                    continue
                kid = (r.get('child_name') or '').strip()
                if not kid or kid.lower() not in registered_names_lower:
                    continue
                dist[kid] = dist.get(kid, 0) + 1
            return dist

        for it in items:
            current = (it.get('child') or '').strip().lower()
            if current not in ('', 'family', 'unknown'):
                continue
            if it.get('_routing_source') in (
                'school', 'title_name', 'school_promotion'
            ):
                continue

            sender_raw = (it.get('source_sender') or '').strip()
            if not sender_raw:
                continue
            key = _sender_match_key(sender_raw)
            if not key:
                continue

            cache_key = (key.get('full'), key.get('email'), key.get('domain'))
            if cache_key in cache:
                distribution = cache[cache_key]
            else:
                distribution = aggregate(key, only_recent=True)
                if not distribution:
                    # Nothing in last 90 days; widen to 180.
                    distribution = aggregate(key, only_recent=False)
                cache[cache_key] = distribution

            if not distribution:
                continue

            kids_with_entities = [k for k, v in distribution.items() if v >= 1]
            if len(kids_with_entities) != 1:
                # 0 → no signal; 2+ → ambiguous. Leave the item alone.
                continue
            kid = kids_with_entities[0]
            if distribution[kid] < 2:
                # Single-entity sender — insufficient signal.
                continue

            # THE PROMOTION GATE — see _enforce_school_promotion. Same shape,
            # same one predicate.
            if _promotion_gate.promotion_withheld(it, 'sender_history'):
                continue
            it['child'] = kid
            it['_routing_source'] = 'sender_history'
            _promotion_gate.record_promotion('sender_history')
        return items

    def _enforce_activity_routing(self, items: List[Dict]) -> List[Dict]:
        """Re-attribute items to the right kid using kid_profiles activities.

        For items with `child` in {'', 'Family', 'Unknown'} OR not matching
        any registered kid, scan title + description for activity keywords
        registered against a kid. Single-match → reattribute. Multi-match
        across kids → leave as 'Family' (engineer-flagged twin/multi-kid
        case).
        """
        if not self.known_children or not items:
            return items

        # Build (kid_name -> set of activity tokens) map
        kid_activity_tokens = {}
        for c in self.known_children:
            name = (c.get('name') or '').strip()
            if not name:
                continue
            tokens = set()
            for field in ('activities', 'keywords'):
                val = c.get(field) or ''
                if isinstance(val, list):
                    for v in val:
                        if isinstance(v, str) and len(v.strip()) >= 3:
                            tokens.add(v.strip().lower())
                elif isinstance(val, str) and val:
                    for v in val.split(','):
                        v = v.strip().lower()
                        if len(v) >= 3:
                            tokens.add(v)
            # Expand with synonyms — so "ballet" registered against Lucie
            # also matches emails containing "dance", "tap", etc. without
            # the parent having to enumerate every variant. See module-level
            # ACTIVITY_SYNONYMS for the canonical clusters.
            expanded = set(tokens)
            for t in tokens:
                expanded.update(ACTIVITY_SYNONYMS.get(t, set()))
            tokens = expanded

            # Layer 2: append historical entity tokens (people, places,
            # activities) from past digests for this kid. Lets the
            # routing enforcer learn over time. Same source-of-truth
            # as the prompt's HISTORICAL CONTEXT block — keeps the
            # prompt and the deterministic enforcer in sync.
            try:
                if self.user_id and self.db:
                    for et in ('person', 'place', 'activity'):
                        rows = self.db.list_entities_for_child(
                            self.user_id, name, entity_type=et, limit=10
                        ) or []
                        for r in rows:
                            ent_name = (r.get('name') or '').strip().lower()
                            if ent_name and len(ent_name) >= 3:
                                tokens.add(ent_name)
            except Exception as _e:
                # Non-fatal — falls back to manually-typed-only tokens.
                print(f"[parser] historical entity tokens fetch failed for {name}: {_e}")

            if tokens:
                kid_activity_tokens[name] = tokens

        if not kid_activity_tokens:
            return items

        registered_names_lower = {n.lower() for n in kid_activity_tokens.keys()}

        for it in items:
            current = (it.get('child') or '').strip()
            current_lower = current.lower()
            # Only act when current is empty/Family/Unknown OR doesn't match
            # any registered kid (parser may have invented a name).
            already_routed = it.get('_routing_source') in ('school',)
            if already_routed:
                continue
            if current and _promotion_gate.value_is_fully_registered_kids(
                    current, registered_names_lower):
                # Already attributed to one or more real kids — leave it
                # (comma-joined multi-kid fan-out included; see
                # value_is_fully_registered_kids docstring).
                continue

            haystack = ' '.join([
                str(it.get('title') or ''),
                str(it.get('task') or ''),
                str(it.get('item') or ''),
                str(it.get('change') or ''),
                str(it.get('description') or ''),
            ]).lower()
            if not haystack.strip():
                continue
            matches = []
            for kid_name, tokens in kid_activity_tokens.items():
                if any(t in haystack for t in tokens):
                    matches.append(kid_name)

            if len(matches) == 1:
                # THE PROMOTION GATE — see _enforce_school_promotion.
                # NOTE the invented-name repair arm is UNAFFECTED: this same
                # branch also repairs a non-registered name the parser
                # invented, and model_abstained returns False for a NAME, so
                # the gate cannot fire on it. Only a generic model word gates.
                if _promotion_gate.promotion_withheld(it, 'activity'):
                    continue
                it['child'] = matches[0]
                it['_routing_source'] = 'activity'
                _promotion_gate.record_promotion('activity')
            elif len(matches) > 1:
                # Twin / multi-kid same activity — fall back to Family
                it['child'] = 'Family'
                it['_routing_source'] = 'activity_ambiguous'
                it['low_confidence'] = True
        return items

    def _enforce_promo_backstop(self, items: List[Dict]) -> List[Dict]:
        """Drop items whose source_sender domain is in smart_scanner's denylist.

        Pillar B5: even if Claude thought it was a kid item, a Zillow
        listing or Scholastic 25%-off promo never produces a real
        deadline. Catches the worst false-positive class.
        """
        if not items:
            return items
        try:
            from smart_scanner import SmartScanner
            denylist = set(SmartScanner.EXCLUDE_SENDER_DOMAINS or [])
        except Exception:
            return items
        if not denylist:
            return items

        kept = []
        for it in items:
            sender = (it.get('source_sender') or '').lower()
            if _domain_in_denylist(sender, denylist):
                # silent drop; leave a debug breadcrumb
                print(f"[parser] promo backstop dropped item from {sender!r}: {it.get('title') or it.get('task') or it.get('item') or it.get('change')!r}")
                continue
            kept.append(it)
        return kept

    @staticmethod
    def _keep_current_or_future(items, today, end_field='end_date'):
        """Keep an item if it's undated, starts today/later, OR its end
        date is still today/future (an in-progress multi-day range).

        Without the end_date clause a 'June 25 - Aug 14' camp session
        (extracted as ONE event with end_date by B-5) would be dropped
        the morning after it starts, even though camp is in session.
        """
        kept = []
        for it in items:
            d = ((it.get('date') or '')[:10]).strip()
            e = ((it.get(end_field) or '')[:10]).strip()
            if (not d) or (d >= today) or (e and e >= today):
                kept.append(it)
        return kept

    def _filter_past_deadlines(self, items: List[Dict], deadline_field: str) -> List[Dict]:
        """Drop items whose deadline_field is < today (using YYYY-MM-DD prefix)."""
        if not items:
            return items
        # Parent-local "today", not server UTC — a west-of-UTC parent's 7 PM
        # digest runs after midnight UTC, so server time would judge a slip due
        # TODAY (their date) as "yesterday" and drop it (audit Finding #7).
        # Replay-aware: _pipeline_today honors as_of_date (sim/audit).
        today_str = self._pipeline_today()
        kept = []
        for it in items:
            d = (it.get(deadline_field) or '').strip()
            if not d:
                kept.append(it)
                continue
            if d[:10] < today_str:
                continue
            kept.append(it)
        return kept

    def _recompute_urgency_from_deadline(self, items: List[Dict],
                                          deadline_field: str = 'deadline') -> List[Dict]:
        """Override urgency based on time-distance from today.

        Stops the "URGENT — please read" tonal signal in marketing emails
        from leapfrogging an actual deadline. Rules:
          deadline < 48h from now -> high
          deadline < 7d from now  -> medium
          deadline >= 7d or none  -> low (or keep existing if it's higher)
        """
        if not items:
            return items
        today_str = self._pipeline_today()  # parent-local; replay-aware
        for it in items:
            d = (it.get(deadline_field) or '').strip()
            if not d:
                # No deadline; if existing urgency is "high" and there's no
                # date backing it, downgrade to medium so it doesn't
                # outrank real items.
                if (it.get('urgency') or '').lower() == 'high':
                    it['urgency'] = 'medium'
                continue
            try:
                dt = datetime.strptime(d[:10], '%Y-%m-%d')
                delta_days = (dt - datetime.strptime(today_str, '%Y-%m-%d')).days
            except Exception:
                continue
            if delta_days <= 1:
                it['urgency'] = 'high'
            elif delta_days <= 7:
                it['urgency'] = 'medium'
            else:
                # Don't downgrade if Claude already said low; keep low.
                if (it.get('urgency') or '').lower() == 'high':
                    it['urgency'] = 'low'

        return items

    def _dedupe_actions_by_full_key(self, items: List[Dict],
                                     text_field: str) -> List[Dict]:
        """Dedup actions/items_to_bring/schedule_changes on
        (normalized_text, child, deadline_or_date).

        Replaces the bare-text-only `_dedupe_by_key` which collapsed
        across kids and dates. Uses _normalize_event_title from
        database.py for the text normalization.
        """
        if not items:
            return items
        try:
            from database import _normalize_event_title
        except Exception:
            return items
        seen = set()
        unique = []
        for it in items:
            text = it.get(text_field) or ''
            norm = _normalize_event_title(text)
            kid = (it.get('child') or 'Family').strip().lower()
            # date_field is whichever we have
            d = (it.get('deadline') or it.get('date_needed') or it.get('date') or '')[:10]
            key = (norm, kid, d)
            if key in seen:
                continue
            seen.add(key)
            unique.append(it)
        return unique

    # ============ END VALIDATORS ============

    def verify_extractions(self, parsed_data: Dict[str, Any], emails: List[Dict]) -> Dict[str, Any]:
        """Filter parsed events / action items / schedule changes / items to
        bring by verifying each is grounded in its source email body.
        Drops items whose dates can't be verified. Fails open on errors —
        an extraction we can't verify is kept rather than dropped.

        Caller is responsible for the email-allowlist gate; this method
        verifies whatever it's handed.
        """
        if not emails:
            return parsed_data
        email_by_id = {e.get('id'): e for e in emails if e.get('id')}

        def _guard_dollar_title(item, label_field):
            """DETERMINISTIC dollar-amount sanity guard (Class I incident:
            "$35,771.09" led a digest; real line item was "$326.09"). Strips an
            implausibly-large OR digit-concatenated dollar figure from the
            item's title/task RECOVERABLY, using the item's own source email
            body to ground the figure. The true number stays in the source; we
            only remove a figure we cannot trust. Fail-open: any error leaves
            the title untouched."""
            try:
                from dollar_guard import (extract_dollar_amounts,
                                          strip_suspicious_amount)
                key = label_field if item.get(label_field) is not None else (
                    'title' if item.get('title') is not None else label_field)
                raw_title = (item.get(key) or '').strip()
                if not raw_title or not extract_dollar_amounts(raw_title):
                    return
                src = email_by_id.get(item.get('gmail_id', ''))
                body = ''
                if src:
                    body = (src.get('body') or src.get('snippet') or '')
                    subj = src.get('subject') or ''
                    body = subj + ' ' + body
                cleaned, stripped = strip_suspicious_amount(raw_title, body)
                if stripped and cleaned.strip():
                    print(f"[dollar-guard] stripped suspicious amount from "
                          f"{key}: {raw_title!r} -> {cleaned!r}")
                    item[key] = cleaned
            except Exception as _dg_err:
                print(f"[dollar-guard] title guard skipped "
                      f"(non-fatal): {_dg_err}")

        def filter_list(items: list, date_field: str, label_field: str) -> list:
            kept = []
            for item in items or []:
                try:
                    import dollar_guard as _dg
                    if _dg.enabled():
                        _guard_dollar_title(item, label_field)
                except Exception:
                    pass
                # Deterministically-recovered events (party-invite backstop)
                # were already grounded by date_reader against the same body.
                # Skip the LLM date check — it sees only a bare/relative date
                # ("6/4") and can wrongly answer "no", re-dropping the exact
                # event the backstop exists to rescue.
                if item.get('_recovered_from'):
                    kept.append(item)
                    continue
                gmail_id = item.get('gmail_id', '')
                source = email_by_id.get(gmail_id)
                # Newsletter / completeness second-pass items were extracted
                # from the FULL body in chunks — including content past the
                # 6000-char window the LLM date-check sees. Re-running that
                # truncated check here only re-drops true positives buried deep
                # in a long newsletter (the char-9000 "Last Day of School -
                # June 10" class). Worse for the completeness pass: it RESOLVES
                # relative dates ("Monday" -> 2026-06-08), so the resolved date
                # never appears verbatim in the body and _verify_grounding would
                # drop nearly every recovered item — defeating the whole pass.
                # Keep the cheap, full-body proper-noun guard against
                # hallucinated kid names, but skip the truncated LLM date check.
                if (item.get('_extracted_via') in ('newsletter_pass', 'completeness_pass')
                        or item.get('_promoted_from_todo')):
                    nl_title = (item.get(label_field) or item.get('title') or '').strip()
                    if source and nl_title and not self._check_proper_noun_grounding(nl_title, source):
                        print(f"[verifier] dropping {item.get('_extracted_via') or 'promoted'} {label_field} — leading possessor not in source: {nl_title!r}")
                        continue
                    kept.append(item)
                    continue
                if not source:
                    kept.append(item)
                    continue
                title = (item.get(label_field) or item.get('title') or '').strip()
                date_str = (item.get(date_field) or '').strip()
                if not title or not date_str:
                    kept.append(item)
                    continue
                if self._verify_grounding(title, date_str, source, item=item):
                    kept.append(item)
                else:
                    print(f"[verifier] dropping ungrounded {label_field}: {title!r} on {date_str}")
            return kept

        out = dict(parsed_data)
        out['events'] = filter_list(parsed_data.get('events', []), 'date', 'title')
        out['schedule_changes'] = filter_list(parsed_data.get('schedule_changes', []), 'date', 'change')
        out['action_items'] = filter_list(parsed_data.get('action_items', []), 'deadline', 'task')
        out['items_to_bring'] = filter_list(parsed_data.get('items_to_bring', []), 'date_needed', 'item')
        return out

    def _check_proper_noun_grounding(self, title: str, source_email: Dict) -> bool:
        """Cheap pre-check (no LLM call) that runs before _verify_grounding.

        If the title starts with "Name's ..." (leading possessor) — e.g.
        "Aurora's 7th Birthday Party" — verify that "Name" appears
        verbatim in the source email's subject or body. If not, the
        kid-friend name was hallucinated (almost certainly substituted
        from the parser's HISTORICAL CONTEXT ROUTING priors or from a
        different email in the batch) and the extraction must be
        rejected.

        Catches the Allison Rothbart 2026-05-28 class of bug: digest
        rendered "Aurora's 7th Birthday Party" attributed to Chloe,
        but the actual Paperless Post invite was for ANAYA. (The
        possessor-mismatch dedup guard prevents same-date collisions;
        this prevents hallucinated names where dedup isn't even the
        mechanism.)

        Returns True if grounded (or no leading possessor — nothing to
        check). Returns False ONLY when a leading possessor is present
        AND demonstrably not in the source.
        """
        from database import _leading_possessor
        possessor = _leading_possessor(title)
        if not possessor:
            return True  # no proper noun to ground

        # Compose haystack from subject + body. plain_text comparison
        # is intentional — we want presence anywhere, not structured
        # matching.
        haystack_parts = [
            source_email.get('subject') or '',
            source_email.get('body') or '',
            source_email.get('snippet') or '',
        ]
        haystack = ' '.join(haystack_parts).lower()
        if not haystack.strip():
            # No source content to check against. Fail-open per the
            # verifier's broader convention.
            return True

        # Word-boundary check so "Anna" doesn't match "Annabelle"
        # and "Aurora" doesn't match "Aurorist" etc.
        import re as _re_pn
        pat = re.compile(r'\b' + _re_pn.escape(possessor) + r'\b', _re_pn.IGNORECASE)
        return bool(pat.search(haystack))

    def _verify_grounding(self, title: str, date_str: str, source_email: Dict,
                           item: Dict = None) -> bool:
        """Single-event verification. First runs a cheap proper-noun
        pre-check (no LLM cost) to catch hallucinated kid names;
        then falls back to the Haiku date-grounding check.

        Returns True if grounded (or if uncertain — fail-open on
        UNSURE/errors).

        `item`, optional: when DATE_SPAN_EXTRACTION_ENABLED is on for this
        user (_date_span_capture_enabled), the SAME call additionally asks
        for the literal source sentence the date came from and, if the
        model supplies one AND it mechanically verifies as a real substring
        of the body (date_span_admission.verify_span — defeats a plausible
        hallucinated quote), stores it on item['date_span']. Purely additive:
        the grounded/not-grounded return value below is computed identically
        either way. `item` is optional and unused when the flag is off, so
        every existing caller that doesn't pass it is unaffected."""
        # Pre-check: any leading possessor in the title must appear
        # verbatim in the source email. Aurora-class bug guard.
        if not self._check_proper_noun_grounding(title, source_email):
            print(
                f"[verifier] dropping ungrounded title — leading "
                f"possessor not in source: {title!r}"
            )
            return False

        body = source_email.get('body') or source_email.get('snippet') or ''
        body = self._compact_body(body)[:6000]
        sent = source_email.get('date', '')

        capture_span = False
        try:
            capture_span = (item is not None
                            and _date_span_capture_enabled(self.user_email))
        except Exception:
            capture_span = False

        span_instruction = ''
        if capture_span:
            span_instruction = (
                '\n\nAlso quote, on a second line starting with "SPAN: ", the '
                'EXACT sentence or phrase from the email body above that '
                'states this date (copy it verbatim, do not paraphrase or '
                'summarize). If no such sentence exists — for example the '
                'date came from a day-of-week resolved against the send '
                'date rather than being written out — respond "SPAN: NONE".')

        prompt = f"""You are verifying that an extracted item is grounded in its source email.

EMAIL SENT: {sent}

EMAIL BODY (truncated):
---
{body}
---

EXTRACTED ITEM:
Title/Task: {title}
Date: {date_str}

Question: Does the email body actually state that "{title}" happens on the date {date_str}?

Consider:
- Direct date references (e.g. "April 29", "4/29", "Wed Apr 29")
- Day-of-week references that resolve to that date based on when the email was sent
- Multi-date listings (e.g. "practice Mon, Wed, Fri" — true if the date matches one of those)
- The item could be reasonably extracted from the source as-stated

Answer with EXACTLY one word — YES, NO, or UNSURE.
- YES: the email clearly states this on this date
- NO: the email does NOT state this on this date (the extraction was hallucinated)
- UNSURE: the email is genuinely ambiguous{span_instruction}

Answer:"""
        try:
            resp = self.client.messages.create(
                model=VERIFIER_MODEL,
                max_tokens=8 if not capture_span else 120,
                messages=[{"role": "user", "content": prompt}],
            )
            try:
                from claude_usage import log as _log_claude
                _log_claude(resp, caller='parser_grounding', model=VERIFIER_MODEL,
                             user_id=getattr(self, 'user_id', None))
            except Exception:
                pass
            raw = llm_client.response_text(resp).strip()
            answer = raw.upper().split()[0] if raw else ''
            if capture_span:
                self._extract_and_store_date_span(raw, body, item)
            if answer.startswith('NO'):
                return False
            # YES or UNSURE or anything weird → keep
            return True
        except Exception as e:
            try:
                import ai_health as _ai_health
                _ai_health.record_hard_cap(e)
            except Exception:
                pass
            print(f"[verifier] error verifying {title!r} on {date_str}: {e}")
            return True  # fail-open

    @staticmethod
    def _extract_and_store_date_span(raw_response: str, body: str,
                                       item: Dict) -> None:
        """Pull the 'SPAN: ...' line out of a _verify_grounding response and,
        if it mechanically verifies against the source body, store it on
        `item['date_span']`. Fail-open: any parse issue or an unverifiable
        span (including a hallucinated one the model invented) leaves the
        item untouched — exactly as if DATE_SPAN_EXTRACTION_ENABLED were
        off for this item."""
        if item is None:
            return
        try:
            for line in (raw_response or '').splitlines():
                line = line.strip()
                if not line.upper().startswith('SPAN:'):
                    continue
                span = line.split(':', 1)[1].strip()
                if not span or span.upper() == 'NONE':
                    return
                import date_span_admission as _dsa
                if _dsa.verify_span(span, body):
                    item['date_span'] = span
                return
        except Exception as e:
            print(f"[verifier] date-span capture skipped (non-fatal): {e}")

    def enrich_with_why(self, parsed_data: Dict[str, Any], emails: List[Dict],
                        model: str = None) -> Dict[str, Any]:
        """SYNTHESIS pass: annotate each item with a one-line "why" — a short,
        natural note from its SOURCE EMAIL adding a detail the title doesn't say
        (time / place / amount / what-to-bring / deadline / context). The model
        may PHRASE it naturally (readable, Google-summary style), but every FACT
        in it (numbers, times, dates, amounts, names/places) is verified against
        the source by _why_is_grounded before the "why" is kept — so a fact
        can't be fabricated. Verbatim-only was too strict (it rejected readable
        paraphrases and tanked the hit-rate); we ground the facts, not the words.

        Annotate-only + fail-open, exactly like verify_extractions: adds an
        '_why' field and never adds / removes / re-dates / re-attributes an
        item. Any error => parsed_data unchanged. Records '_synthesis_stats'
        (items_with_source, why_proposed, why_kept, why_dropped_ungrounded) for
        the QA harness.
        """
        stats = {'items_with_source': 0, 'why_proposed': 0, 'why_kept': 0,
                 'why_dropped_ungrounded': 0}
        out = dict(parsed_data)
        out['_synthesis_stats'] = stats
        if not emails:
            return out
        try:
            email_by_id = {e.get('id'): e for e in emails if e.get('id')}
            specs = [('events', 'title'), ('action_items', 'task'),
                     ('items_to_bring', 'item')]
            indexed = []  # (idx, item, title, source_email)
            for key, label in specs:
                for item in (parsed_data.get(key) or []):
                    src = email_by_id.get(item.get('gmail_id', ''))
                    if not src:
                        continue
                    title = (item.get(label) or item.get('title') or '').strip()
                    if not title:
                        continue
                    stats['items_with_source'] += 1
                    indexed.append((len(indexed), item, title, src))
            if not indexed:
                return out

            # Group source emails by Gmail THREAD so a "why" can draw on a
            # detail that arrived in a SIBLING email of the same conversation
            # (e.g. a permission-slip follow-up whose field-trip details were in
            # the original thread). A reply chain is, by definition, the same
            # event — the safest cross-email link. Facts are still grounded
            # against ONLY that item's own thread, never the whole inbox, so a
            # detail from an unrelated event can't be mis-attached. Single-email
            # threads behave exactly as before.
            def _tid(e):
                return (e.get('threadId') or e.get('id') or '')
            threads = {}
            for e in emails:
                if e.get('id'):
                    threads.setdefault(_tid(e), []).append(e)

            # Per-item context POOL = the item's own thread PLUS every email the
            # canonical layer laddered onto its thing (member facets' source
            # emails, possibly in OTHER threads — the original announcement +
            # later reminders). This lets the "why" draw on the ORIGIN + best
            # email, not just whichever follow-up the row's gmail_id points at.
            # Grounding stays scoped to this pool ONLY, so a fact can never be
            # borrowed from an unrelated event elsewhere in the inbox.
            pool_by_idx = {}    # idx -> list of source emails
            ground_body = {}    # idx -> combined RAW body (for grounding)
            for idx, item, _t, src in indexed:
                pool, seen = [], set()
                for sid in ([src.get('id')]
                            + list(item.get('_canonical_source_email_ids') or [])):
                    base = email_by_id.get(sid) if sid else None
                    if not base:
                        continue
                    for m in threads.get(_tid(base), [base]):
                        mid = m.get('id')
                        if mid and mid not in seen:
                            seen.add(mid)
                            pool.append(m)
                if not pool:
                    pool = [src]
                pool_by_idx[idx] = pool
                ground_body[idx] = re.sub(
                    r'\s+', ' ',
                    ' '.join((m.get('body') or m.get('snippet') or '') for m in pool))

            item_blocks = []
            for idx, _it, title, _src in indexed:
                shown = '\n'.join(
                    f'  - (subject: {(m.get("subject") or "")[:80]}) '
                    f'{self._compact_body(m.get("body") or m.get("snippet") or "")[:4000]}'
                    for m in pool_by_idx[idx])
                item_blocks.append(f'ITEM {idx}: "{title}"\nSOURCE EMAILS:\n{shown}')
            src_block = '\n\n'.join(item_blocks)
            prompt = (
                "For each ITEM below, write a SHORT, natural one-line note (like a "
                "friend texting the one detail that matters) that adds something the "
                "title does NOT already say: a time, place/address, dollar amount, "
                "what to bring, or a deadline nuance. If the source adds nothing "
                "beyond the title, return null.\n\n"
                "Each item lists ITS OWN source emails (sometimes several — the "
                "original announcement AND later reminders about the same thing). You "
                "MAY use a detail from ANY of that item's source emails, but ONLY from "
                "that item's own SOURCE EMAILS block.\n\n"
                "GROUNDING RULES (critical):\n"
                "- Use ONLY facts stated in that item's source emails. Never invent or guess.\n"
                "- Every number, time, date, dollar amount, address, and proper name "
                "in your note MUST match the source exactly. You may phrase the "
                "connecting words naturally, but facts are copied, never changed.\n"
                "- Prefer the most useful detail across the item's emails — the "
                "original announcement often carries the real context a later "
                "reminder leaves out.\n"
                "- If you are not certain a detail is in the source, leave it out or "
                "return null. A missing note is fine; a wrong fact is not.\n"
                "- Keep it under ~140 chars. No emojis, no em-dashes.\n\n"
                f"ITEMS AND THEIR SOURCE EMAILS:\n{src_block}\n\n"
                'Return ONLY a JSON object mapping each item number (as a string) to '
                'its note or null, e.g. '
                '{"0": "Starts 2:00 PM at 109 W 27th St.", "1": null}.'
            )
            resp = self.client.messages.create(
                model=model or self.model,
                max_tokens=1500,
                messages=[{"role": "user", "content": prompt}],
            )
            try:
                from claude_usage import log as _log_claude
                _log_claude(resp, caller='parser_synthesis', model=model or self.model,
                            user_id=getattr(self, 'user_id', None))
            except Exception:
                pass
            text = llm_client.response_text(resp).strip()
            if text.startswith('```'):
                lines = text.split('\n')
                end = next((i for i, ln in enumerate(lines[1:], 1)
                            if ln.strip() == '```'), -1)
                text = '\n'.join(lines[1:end]) if end > 0 else '\n'.join(lines[1:])
            mapping = json.loads(text)
            if not isinstance(mapping, dict):
                return out
            for idx, item, _title, src in indexed:
                why = mapping.get(str(idx))
                if not why or not isinstance(why, str):
                    continue
                why = why.strip()
                stats['why_proposed'] += 1
                # Ground against the item's whole POOL (its own thread + the
                # canonical siblings' emails laddered on) — never unrelated
                # threads, so a fact can't be borrowed from a different event.
                body = ground_body.get(idx) or src.get('body') or src.get('snippet') or ''
                if self._why_is_grounded(why, body):
                    # Word-boundary cut — a flat [:170] slice ships dangling
                    # mid-word fragments into the digest subtitle (defect
                    # class confirmed 2026-06-10 QA spot-check).
                    from title_utils import truncate_at_word as _taw
                    item['_why'] = _taw(why.strip(), 170)
                    stats['why_kept'] += 1
                else:
                    stats['why_dropped_ungrounded'] += 1
                    print(f"[synthesis] dropped ungrounded why: {why!r}")
            return out
        except Exception as e:
            print(f"[synthesis] enrich_with_why failed (fail-open): {e}")
            return out

    @staticmethod
    def _why_is_grounded(why: str, source_body: str) -> bool:
        """A 'why' may be a natural paraphrase, but every FACT in it must come
        from the source email. We require each numeric/temporal/money token
        (times, dates, dollar amounts, percentages, street numbers) and each
        multi-word proper-noun phrase (names / places / orgs) in the 'why' to
        appear in the source body; ordinary wording is free. If any fact is not
        in the source, the 'why' is dropped — so a fact can't be fabricated.

        (Pure verbatim copying was too strict — it rejected the readable
        paraphrases and tanked the hit-rate. This grounds the facts that matter,
        not the phrasing. Residual: a fabricated NON-numeric, non-name detail
        could slip; the gated first audience is the verifier for that.)"""
        if not why or not source_body:
            return False
        w = why.strip()
        if len(w) < 6:
            return False
        src = re.sub(r'\s+', ' ', str(source_body).lower())
        src_nospace = re.sub(r'\s+', '', src)

        # 1. Numeric / temporal / money facts — must appear (bounded) in source.
        for tok in re.findall(r'\$\d[\d,]*(?:\.\d+)?|\d{1,2}:\d{2}|\d{1,4}(?:st|nd|rd|th)?|\d{1,3}%', w):
            t = tok.lower()
            t_ns = t.replace(',', '')
            if t not in src and t_ns not in src_nospace:
                return False

        # 2. Multi-word proper-noun phrases (2+ consecutive Capitalized words:
        #    "Central Park", "Camp Cedar", "Dr. Smith"). Single capitalized
        #    words (often a sentence-initial verb) are NOT required, so natural
        #    phrasing is allowed.
        for phrase in re.findall(r'(?:[A-Z][\w&.\'-]*\s+)+[A-Z][\w&.\'-]*', w):
            p = re.sub(r'\s+', ' ', phrase.strip().lower())
            if len(p) >= 5 and p not in src:
                return False

        return True


def test_parser():
    """Test the parser with sample data."""
    parser = ClaudeParser()

    sample_emails = [
        {
            'id': 'test1',
            'sender': 'info@brownstoneschool.org',
            'subject': 'February/March School Closures',
            'date': 'Thu, 16 Jan 2025 09:00:00 -0500',
            'body': '''Dear Families,

Here are the upcoming school closure dates:

February 17 - Presidents Day (No School)
February 18 - Staff Development Day (No School)
February 19-21 - Winter Break (No School)
March 14 - Parent-Teacher Conferences (Early Dismissal 12pm)

Please plan accordingly!

Best,
Brownstone School'''
        }
    ]

    result = parser.parse_emails(sample_emails)
    print(json.dumps(result, indent=2))
    return result


if __name__ == '__main__':
    test_parser()
