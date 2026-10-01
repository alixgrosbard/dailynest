"""INBOUND SMS — a parent texts our number a flyer photo (or plain text) and it
lands in their digest. Phase 1 of the two-way SMS surface.

Ships DARK behind SMS_INBOUND_ENABLED (default OFF, read at CALL TIME so a
Render flip takes effect on the next webhook with no redeploy — house idiom,
same as forward_in.forward_in_enabled) AND the existing SMS pilot user gate
(sms_moments.user_in_pilot). Both must pass for any processing.

The web route (web_server.py POST /webhooks/twilio/sms) is a thin shell: it
validates the Twilio signature (fail-closed 403) and returns 404 when the flag
is off, then hands the parsed form params to process_inbound_sms() here.
Everything unit-testable lives in this module so tests can drive the whole path
without a live request or network.

The cardinal sin is a wrong date. So the one new behavior is CONFIRM-BEFORE-ADD:
we only auto-commit when the parser produced at least one item with a date that
is grounded in the text the parent sent (date_provenance.date_in_source). If
everything is dateless, reads like a question, or OCR came back thin, we persist
NOTHING to the digest, hold the parsed payload keyed by MessageSid, and ask
"Want me to add this to your Digest? Reply YES." A plain YES commits the held
payload verbatim — dates are never re-inferred.

Safety posture (mirrors forward_in):
  - Fail-CLOSED on auth: the route rejects a bad/absent signature with 403.
  - Fail-SILENT on sender matching: an unknown or un-opted-in number is
    dropped with a 200 and NO reply. We never confirm to a stranger whether a
    number is a customer.
  - Fail-OPEN on processing: any extraction/OCR/persist error is swallowed;
    the inbound is still marked processed so a Twilio retry doesn't pile up.
"""

import os
import json
import re
from datetime import datetime, timedelta

import date_provenance
import db_portable
import sms_moments
import sms_service
import llm_client
from forward_in import (ingest_synthetic_email, _resolve_state_owner,
                        _user_active, _mark_processed, _obfuscate)


# Provenance prefix on the source_email_id for every SMS-ingested item, and the
# processed_emails marker we dedupe MessageSids + count the daily cap against.
SMS_PREFIX = 'sms-'

FOUNDER_WORK_RECORD_URL = (
    'https://app.notion.com/p/3d94f2f99ec581a7a7e0c199a26c41e4')

# Per-user texts accepted per 24h. A parent snapping a stack of flyers is fine;
# this is only a runaway guard. Same spirit as forward_in's MAX_FORWARDS_PER_DAY.
MAX_TEXTS_PER_DAY = 30

# Only one media attachment is read in Phase 1.
MAX_MEDIA = 1
# Reject an image whose declared/actual size exceeds this (bytes). Checked
# against Content-Length BEFORE download and re-checked while streaming.
MAX_MEDIA_BYTES = 5 * 1024 * 1024

# ---- Reply copy (house voice: warm, human, concise; no em-dashes, no
# exclamation points; founder tone note 2026-07-19: "a bit more playful,
# less robotic, but still concise and to the point") ------------------------
REPLY_ADDED = "Got it. Added: {title}."                  # single item
REPLY_CONFIRM = "Got it. Want this in your digest? Reply YES."
# Date-clarification asks (founder call 2026-07-25: we have her attention in
# a live thread, so ask for the date instead of silently parking it undated).
REPLY_DATE_ASK = "Got it: {title}. What date should I use?"
REPLY_DATE_GUESS = ("Got it: {title}. Is that {guess}? Reply YES, or text "
                    "me the right date.")
REPLY_DATE_APPLIED = "Added: {title}, {when}."
# Multi-item proposal: every parked item carries its own resolved date
# (founder test 2026-07-27, the bake-sale note: "Monday - cupcakes /
# Tuesday - brownies" must propose BOTH with DISTINCT days).
REPLY_MULTI_GUESS = "Got it, {n} things: {listing}. Reply YES to add them."
# NOTHING_FOUND: founder pilot bug 2026-07-19 — we used to ask "want me to
# add this?" even when extraction found nothing, so YES dead-ended at
# "nothing waiting." Never ask a question whose answer is a dead end.
REPLY_NOTHING_FOUND = ("Hmm, I couldn't find a date or to-do in that one. "
                       "Try a photo of the flyer itself, or just text me "
                       "the details.")
# PHOTO WE COULD NOT READ. Distinct from NOTHING_FOUND on purpose (founder
# 2026-08-30): when the vision step returns nothing, the old reply claimed
# there was no date in the photo AND told her to "try a photo of the flyer
# itself" -- while she was looking at the photo she had just sent, whose
# text plainly named a date. Two different failures deserve two different
# sentences; conflating them sent her chasing a fix that could not work.
REPLY_PHOTO_UNREADABLE = ("Hmm, I couldn't read that photo. Send it again, "
                          "or just text me the details and I'll add them.")
REPLY_ALREADY = "Good news, that one's already in your digest."
# Past-dated content is DROPPED, not stored -- saying "already in your
# digest" was a lie a quick digest check would expose (red-team 2026-08-03).
REPLY_PAST_DATED = ("Looks like that date has already passed, so I didn't "
                    "add it. Text me anything upcoming and I'm on it.")
# Non-kid PHOTO content (founder copy 2026-07-26): the parser found items
# but nothing ties them to her kids. Saying "couldn't find a date or to-do"
# would be false — be honest and hand her the override. Scoped to photos:
# TYPED text never gets this question (founder ruling 2026-07-25, "of
# course I want it in my digest").
# "Reply YES", not "just say the word": the parked payload only commits on
# _is_yes's exact tokens, so an invited free-form answer ("yes add it
# please") re-parsed as fresh content and silently orphaned the photo
# (design review 2026-08-03).
REPLY_NOT_KID = ("Hmm, this doesn't look kid-related. Still want it in "
                 "your digest? Reply YES and I'll add it.")
REPLY_NOT_KID_DATELESS = ("Hmm, this doesn't look kid-related, and I don't "
                          "see a date. Want it in your digest? Text me the "
                          "date and I'll add it.")
REPLY_YES_NOTHING = ("Nothing waiting to add right now. Text me a flyer or "
                     "the details and I'm on it.")
REPLY_QUESTION = ("I can't answer questions quite yet, that's coming soon. "
                  "For now, text me photos or details and I'll add them to "
                  "your digest.")
REPLY_AUDIO = ("Voice notes are coming soon. For now, text me the words or "
               "a photo.")
REPLY_TOO_MANY_MEDIA = ("One attachment at a time for me, please. Send the "
                        "next one and I'll grab it too.")
REPLY_RATE_LIMITED = ("That's a lot of texts today, nicely done. I'll pick "
                      "back up tomorrow.")

AUDIO_CONTENT_PREFIX = 'audio/'


def sms_inbound_enabled() -> bool:
    """OFF by default. Flip SMS_INBOUND_ENABLED=1/true/yes/on in Render once the
    Twilio inbound webhook is pointed at /webhooks/twilio/sms. Read at CALL
    TIME so the flip needs no redeploy."""
    v = (os.environ.get('SMS_INBOUND_ENABLED') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


def freetext_correction_enabled() -> bool:
    """OFF by default (2026-08-02, Bug B). A message that isn't a bare kid
    reply, date reply, or undo phrase currently falls through to fresh
    parsing and can mint a bogus NEW item from a correction sentence
    (founder incident: "ignore tie dye day, remove that" became a new task
    needing its own date). This flag gates a narrow, tight-schema model
    call that classifies such a message as rename/remove/none against the
    item(s) just texted in, before it falls through. Needs bench-testing
    against real founder screenshots before flipping -- see
    docs/handoffs/SMS_KID_ATTRIBUTION_AND_CORRECTION_PLAN_2026-08-02.md.
    Read at call time."""
    v = (os.environ.get('SMS_FREETEXT_CORRECTION_ENABLED') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _tie(db, pk: str) -> str:
    """Insert-order tie-break column for a created_at tie: SQLite's rowid,
    or the table's own key on Postgres (db_portable.insertion_order_column)."""
    return db_portable.insertion_order_column(db, pk)


def _texts_today(db, user_id: str) -> int:
    """Count SMS ingests this user accepted in the last 24h (processed_emails
    rows carrying SMS_PREFIX). Mirrors forward_in._forwards_today but scoped to
    the sms- marker so it never collides with the forward cap."""
    try:
        with db._connection() as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT COUNT(*) FROM processed_emails "
                "WHERE user_id = ? AND email_id LIKE ? "
                "AND processed_at >= ?",
                (user_id, SMS_PREFIX + '%', db_portable.utc_stamp(days=1)))
            row = cur.fetchone()
            return int(row[0]) if row else 0
    except Exception:
        return 0


def _is_yes(text: str) -> bool:
    """A plain YES (case/whitespace-insensitive). Only a bare affirmation
    commits a held payload — 'yes please add the thing' is NOT a bare YES, so
    it flows through as a fresh message instead of silently committing."""
    return (text or '').strip().lower().rstrip('.!') in (
        'yes', 'y', 'yep', 'yeah', 'sure', 'ok', 'okay', 'add it',
        'yes please')


_MONTHS = {m: i for i, m in enumerate(
    ['jan', 'feb', 'mar', 'apr', 'may', 'jun',
     'jul', 'aug', 'sep', 'oct', 'nov', 'dec'], start=1)}
_WEEKDAYS = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday',
             'saturday', 'sunday']


def _parse_date_reply(text: str, tz_name: str = None, now=None):
    """Resolve a SHORT date-shaped reply to an ISO date, else None.

    Only consulted when something is parked awaiting a date, so this reads
    "Aug 28" / "8/28" / "Tuesday" / "tomorrow" / "the 28th" as the ANSWER to
    our question (founder call 2026-07-25: ask for the date instead of
    degrading to an undated to-do). Deterministic, resolves FORWARD only,
    and refuses anything long enough to be a fresh message.
    """
    from datetime import date as _date, timedelta as _td
    raw = (text or '').strip().lower().strip('.!')
    if not raw or len(raw.split()) > 4:
        return None
    raw = re.sub(r"^(it'?s|its|on|the)\s+", '', raw).strip()
    try:
        from time_utils import local_now
        today = (now or local_now(tz_name or 'America/New_York')).date()
    except Exception:
        from datetime import datetime as _dt
        today = (now or _dt.now()).date()

    if raw in ('today', 'tonight'):
        return today.isoformat()
    if raw == 'tomorrow':
        return (today + _td(days=1)).isoformat()

    wd = re.sub(r'^(this|next|on)\s+', '', raw)
    if wd in _WEEKDAYS:
        delta = (_WEEKDAYS.index(wd) - today.weekday()) % 7
        if raw.startswith('next ') and delta == 0:
            delta = 7
        return (today + _td(days=delta)).isoformat()

    m = (re.match(r'^([a-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?$', raw)
         or re.match(r'^(\d{1,2})(?:st|nd|rd|th)?\s+([a-z]{3,9})\.?$', raw))
    if m:
        a, b = m.group(1), m.group(2)
        mon_txt, day_txt = (a, b) if a.isalpha() else (b, a)
        mon = _MONTHS.get(mon_txt[:3])
        if mon:
            return _forward_date(today, mon, int(day_txt))

    m = re.match(r'^(\d{1,2})[/-](\d{1,2})(?:[/-](\d{2,4}))?$', raw)
    if m:
        mon, day = int(m.group(1)), int(m.group(2))
        if m.group(3):
            yr = int(m.group(3))
            yr += 2000 if yr < 100 else 0
            try:
                return _date(yr, mon, day).isoformat()
            except ValueError:
                return None
        return _forward_date(today, mon, day)

    m = re.match(r'^(\d{1,2})(?:st|nd|rd|th)$', raw)
    if m:
        return _forward_date(today, today.month, int(m.group(1)))
    return None


def _forward_date(today, month, day):
    """Next future date matching month/day. Never past — a bare 'Aug 28'
    asked in September means next year."""
    from datetime import date as _date
    for yr in (today.year, today.year + 1):
        try:
            cand = _date(yr, month, day)
        except ValueError:
            continue
        if cand >= today:
            return cand.isoformat()
    return None


def _pending_titles(parsed: dict) -> list:
    """Human titles of the items sitting in a parked payload."""
    out = []
    # Each bucket names its item differently; schedule_changes uses 'change'
    # (a 2026-07-26 fixture test caught the ask saying "Got it: that.").
    # Tuple of candidates per bucket, first non-empty wins.
    for key, fields in (('events', ('title', 'event', 'name')),
                        ('action_items', ('task', 'title')),
                        ('schedule_changes', ('change', 'title', 'summary')),
                        ('items_to_bring', ('item', 'title', 'name'))):
        for it in (parsed.get(key) or []):
            if not isinstance(it, dict):
                continue
            for f in fields:
                if (it.get(f) or '').strip():
                    out.append(it[f].strip())
                    break
    return out


_DATE_PHRASE_RE = re.compile(
    r'\b(today|tonight|tomorrow'
    r'|(?:this|next)\s+(?:mon|tues|wednes|thurs|fri|satur|sun)day'
    r'|(?:mon|tues|wednes|thurs|fri|satur|sun)day'
    r'|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{1,2}(?:st|nd|rd|th)?'
    r'|\d{1,2}[/-]\d{1,2}(?:[/-]\d{2,4})?'
    r')\b', re.IGNORECASE)


def _resolve_date_phrase(text: str, tz_name: str = None, now=None):
    """Find a day the PARENT wrote inside a longer message and resolve it.

    "Remind me to send the form on Wednesday" -> next Wednesday. Powers the
    no-question commit path: she typed the day herself, so honoring it is
    not inventing a date. Returns None when her words name no day, which
    falls back to asking. First match wins (people put the day once)."""
    m = _DATE_PHRASE_RE.search(text or '')
    if not m:
        return None
    return _parse_date_reply(m.group(1), tz_name, now=now)


def _looks_kid_related(db, owner_uid, parsed: dict,
                       combined_text: str) -> bool:
    """Does anything tie this capture to the household's kids? True when any
    parsed item carries a child, or any registered kid's first name appears
    in the text. Fail-OPEN toward kid-related — the not-kid question is a
    speed bump we only want when we're fairly sure (founder copy
    2026-07-26)."""
    try:
        for key in ('events', 'action_items', 'schedule_changes',
                    'items_to_bring'):
            for it in (parsed.get(key) or []):
                if isinstance(it, dict) and (
                        it.get('child') or it.get('child_name') or ''
                ).strip():
                    return True
        text = (combined_text or '').lower()
        for c in (db.get_user_children(owner_uid) or []):
            first = ((c.get('name') or '').split() or [''])[0].lower()
            if len(first) > 2 and first in text:
                return True
        # School/camp vocabulary counts as kid signal: flyers rarely name a
        # specific kid ("MAPLE GROVE ELEMENTARY ... Early Dismissal"), and
        # the not-kid question must never speed-bump the core use case.
        if _KID_DOMAIN_RE.search(text):
            return True
        # The kids' REGISTERED SCHOOL names count too (founder bake-sale
        # note 2026-07-27: "Bake sale - ethical culture" names her kids'
        # school, not a kid, and carries no generic school word). Match on
        # distinctive words from each child's school field; require two
        # hits for multi-word names so 'culture' alone can't false-match.
        for c in (db.get_user_children(owner_uid) or []):
            school_words = [w for w in _content_words_sms(c.get('school'))
                            if len(w) > 3 and w not in ('school',)]
            if not school_words:
                continue
            hits = sum(1 for w in school_words if w in text)
            if hits >= min(2, len(school_words)):
                return True
        return False
    except Exception:
        return True


_KID_DOMAIN_RE = re.compile(
    r'\b(school|elementary|kindergarten|preschool|camp|grade|class(?:room)?|'
    r'teacher|principal|pta|pto|recess|aftercare|after-school|carpool|'
    r'dismissal|dismissed|permission slip|field trip|spirit (?:day|week)|'
    r'theme day|homework|recital|tuition|backpack|playdate|bake sale|'
    r'book fair|picture day|fundraiser|'
    r'kid|kids|child|children|son|daughter)\b')


def _any_items(parsed: dict) -> bool:
    return bool((parsed or {}).get('events')
                or (parsed or {}).get('action_items')
                or (parsed or {}).get('schedule_changes')
                or (parsed or {}).get('items_to_bring'))


def _single_dateless_item(parsed: dict) -> bool:
    """True when the payload holds EXACTLY ONE item and that item has no
    date of its own — the only shape where a day she typed can safely be
    attached without guessing whose date it is."""
    count = dateless = 0
    for key, field in (('events', 'date'), ('schedule_changes', 'date'),
                       ('action_items', 'deadline'),
                       ('items_to_bring', 'deadline')):
        for it in (parsed.get(key) or []):
            if not isinstance(it, dict):
                continue
            count += 1
            if not (it.get(field) or '').strip():
                dateless += 1
    return count == 1 and dateless == 1


def _merge_parsed(a: dict, b: dict) -> dict:
    """Fold b's buckets into a (used to promote held items to grounded)."""
    out = dict(a or {})
    for key in ('events', 'action_items', 'schedule_changes',
                'items_to_bring'):
        out[key] = list(out.get(key) or []) + list((b or {}).get(key) or [])
    return out


_WEEKDAY_RE = re.compile(
    r'\b(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b',
    re.IGNORECASE)


def _weekday_segments(text: str) -> list:
    """Split text into segments each containing at most ONE weekday: first
    by newlines, then any line carrying multiple weekdays is re-split at
    each weekday token (the single-line-OCR case). Lines with zero or one
    weekday pass through unchanged."""
    out = []
    for ln in (text or '').splitlines():
        ln = ln.strip()
        if not ln:
            continue
        hits = list(_WEEKDAY_RE.finditer(ln))
        if len(hits) <= 1:
            out.append(ln)
            continue
        starts = [m.start() for m in hits]
        # Text before the first weekday joins the first segment.
        bounds = [0] + starts[1:] + [len(ln)]
        for i in range(len(starts)):
            seg = ln[bounds[i]:bounds[i + 1]].strip()
            if seg:
                out.append(seg)
    return out


def _resolve_item_weekdays(parsed: dict, combined_text: str,
                           tz_name: str = None, now=None) -> int:
    """Stamp per-item dates from weekday words in the SOURCE's own lines.

    Founder test 2026-07-27: a note reading "Monday - bring cupcakes /
    Tuesday - bring brownies" produced two dateless to-dos and a "what date
    should I use?" — but the note NAMED the days. For each held item lacking
    a date, find the source line that mentions the item (shared distinctive
    word) and, if that line carries a weekday, resolve it FORWARD from
    receipt. The days come from her own note, so this is resolution, not
    invention. Items stay HELD (a photo still confirms before committing) —
    but the ask can now propose real dates per item, and one YES commits
    them all with DISTINCT dates. Returns how many items were stamped."""
    # Segment the source by WEEKDAY TOKENS, not only by newlines: OCR may
    # return the whole note as one line ("... Monday - bring cupcakes
    # Tuesday- bring brownies"), and newline-splitting would then put both
    # weekdays in one segment and stamp nothing useful. Each segment is a
    # weekday plus the text up to the next weekday; newline segments that
    # carry exactly one weekday still work as before.
    lines = _weekday_segments(combined_text)
    stamped = 0
    # Pre-pass: word sets per dateless item, so each item can be matched by
    # the words that DISTINGUISH it from its siblings. Parser-enriched
    # titles share boilerplate ("... for Ethical Culture bake sale"), and
    # raw-overlap matching pulled every item toward the header-carrying
    # segment (both items stamped Monday, caught by the flat-OCR test).
    pending = []   # (item_dict, date_field, words)
    for key, text_fields, date_field in (
            ('events', ('title', 'event', 'name'), 'date'),
            ('schedule_changes', ('change', 'title'), 'date'),
            ('action_items', ('task', 'title'), 'deadline'),
            ('items_to_bring', ('item', 'title'), 'deadline')):
        for it in (parsed.get(key) or []):
            if not isinstance(it, dict) or (it.get(date_field) or '').strip():
                continue
            item_text = next((it.get(f) for f in text_fields
                              if (it.get(f) or '').strip()), '') or ''
            words = {w for w in _content_words_sms(item_text) if len(w) > 3}
            if words:
                pending.append((it, date_field, words))

    for idx, (it, date_field, words) in enumerate(pending):
        sibling_words = set()
        for j, (_, _, w2) in enumerate(pending):
            if j != idx:
                sibling_words |= w2
        distinctive = words - sibling_words
        best = None            # (score, weekday_word)
        tied_across_days = False
        for ln in lines:
            m = _WEEKDAY_RE.search(ln)
            if not m:
                continue
            ln_words = _content_words_sms(ln)
            # Distinctive words decide; shared boilerplate only breaks
            # ties among segments the distinctive words can't separate.
            score = (len(distinctive & ln_words) * 100
                     + len(words & ln_words))
            if score <= 0:
                continue
            if best is None or score > best[0]:
                best = (score, m.group(1))
                tied_across_days = False
            elif score == best[0] and \
                    m.group(1).lower() != best[1].lower():
                tied_across_days = True
        if best and not tied_across_days:
            iso = _parse_date_reply(best[1], tz_name, now=now)
            if iso:
                it[date_field] = iso
                stamped += 1
    return stamped


def _content_words_sms(text: str) -> set:
    return {w for w in re.findall(r'[a-z0-9]+', (text or '').lower())
            if len(w) > 2}


def _dated_items_listing(parsed: dict, tz_name: str = None) -> list:
    """[(title, iso_date)] for every held item that now carries a date."""
    out = []
    for key, text_fields, date_field in (
            ('events', ('title', 'event', 'name'), 'date'),
            ('schedule_changes', ('change', 'title'), 'date'),
            ('action_items', ('task', 'title'), 'deadline'),
            ('items_to_bring', ('item', 'title'), 'deadline')):
        for it in (parsed.get(key) or []):
            if not isinstance(it, dict):
                continue
            title = next((it.get(f) for f in text_fields
                          if (it.get(f) or '').strip()), '') or ''
            d = (it.get(date_field) or '').strip()
            if title and d:
                out.append((title.strip(), d))
    return out


def _count_blank_dates(parsed: dict) -> int:
    n = 0
    for key, field in (('events', 'date'), ('schedule_changes', 'date'),
                       ('action_items', 'deadline'),
                       ('items_to_bring', 'deadline')):
        for it in (parsed.get(key) or []):
            if isinstance(it, dict) and not (it.get(field) or '').strip():
                n += 1
    return n


def _suggested_date(parsed: dict):
    """A date the parser DID produce on a held item, if any — the basis for
    'Is that Tue Jul 28?'. Ungrounded is not the same as absent: the parser
    may have read 'Tuesday' off the conversation without a hard anchor, and
    proposing it back is exactly the confirmation we want."""
    for key, field in (('events', 'date'), ('schedule_changes', 'date'),
                       ('action_items', 'deadline'),
                       ('items_to_bring', 'deadline')):
        for it in (parsed.get(key) or []):
            if isinstance(it, dict) and (it.get(field) or '').strip():
                return it[field].strip()
    return None


def _apply_date_to_parsed(parsed: dict, iso_date: str) -> dict:
    """Stamp a confirmed date onto every parked item that LACKS one. Items
    that already carry a date are untouched — she answered about the
    undated ones."""
    for key, field in (('events', 'date'), ('schedule_changes', 'date'),
                       ('action_items', 'deadline'),
                       ('items_to_bring', 'deadline')):
        for it in (parsed.get(key) or []):
            if isinstance(it, dict) and not (it.get(field) or '').strip():
                it[field] = iso_date
    return parsed


_WHATS_WAITING_RE = re.compile(
    r'\b(what|which)\b.{0,30}\b(more|else|other|waiting|pending|those|them|'
    r'they)\b', re.IGNORECASE | re.DOTALL)


def _asks_whats_waiting(text: str) -> bool:
    """Is she asking what's in the holding tray? ("What are the 2 more?",
    "what else is waiting?"). Answerable from local state."""
    return bool(_WHATS_WAITING_RE.search(text or ''))


def _looks_like_question(text: str) -> bool:
    """A caption that reads like a question is never confident enough to
    auto-add — even if the parser happened to find a date, the parent is asking
    us something, not handing us an item. Conservative: a trailing '?' only."""
    return (text or '').strip().endswith('?')


# ---------------------------------------------------------------------------
# DAY QUERIES: "what's happening tomorrow?" (founder asked for this twice in
# two screenshots before it existed, 2026-07-29/30 — she reached for the
# product that wasn't built and got told "coming soon", then got the
# couldn't-find-anything reply because her second try had no question mark).
#
# Answered from her ALREADY-STORED items. No model call, so no new
# extraction risk and no chance of inventing a date: if it isn't in her
# digest, we say so rather than guessing.
# ---------------------------------------------------------------------------

_TODAY_RE = re.compile(r'\btoday\b|\btonight\b', re.I)
_TOMORROW_RE = re.compile(r'\btomorrow\b|\btmrw\b|\btmw\b', re.I)
# The ASK shapes, with or without a question mark. "Thanks what's happening
# tomorrow" has none, which is exactly why it fell through to the parser.
_DAY_QUERY_RE = re.compile(
    r"\b("
    r"what'?s?\s+(happening|going\s+on|up|on\s+deck|the\s+plan)|"
    r"what\s+(do|does|is|are|need|s)\b|"
    r"anything\s+(happening|going\s+on|due|i\s+need)|"
    r"any(thing)?\s+(plans|events)|"
    r"do\s+i\s+need|"
    r"remind\s+me\s+what|"
    r"whats\b"
    r")", re.I)


def _asks_about_day(text: str):
    """Returns 'today', 'tomorrow', or None.

    Requires BOTH a day word and an asking shape, so "library books
    tomorrow" (a statement handing us an item) is NOT treated as a
    question — that distinction is the whole reason this is narrow."""
    t = (text or '').strip()
    if not t:
        return None
    day = ('tomorrow' if _TOMORROW_RE.search(t)
           else 'today' if _TODAY_RE.search(t) else None)
    if not day:
        return None
    if not (_DAY_QUERY_RE.search(t) or t.rstrip().endswith('?')):
        return None
    return day


def _answer_day_query(db, user, day: str, tz_name: str = None) -> str:
    """Her items for today/tomorrow, read straight from the digest state."""
    try:
        import pytz
        tz = pytz.timezone((tz_name or 'America/New_York').strip())
        now = datetime.now(tz)
    except Exception:
        now = datetime.now()
    target = now.date() + timedelta(days=1 if day == 'tomorrow' else 0)
    iso = target.strftime('%Y-%m-%d')
    label = 'Tomorrow' if day == 'tomorrow' else 'Today'
    try:
        events = db.get_moment_candidate_events(user['id'], iso) or []
        actions = db.get_moment_candidate_actions(user['id'], iso) or []
    except Exception as e:                            # noqa: BLE001
        print(f"[sms] day query failed (non-fatal): {e}")
        events, actions = [], []

    parts = []
    for a in actions:                                 # to-dos lead
        t = _sms_phrase(_clean_text(a.get('task') or ''))
        if t:
            parts.append(t)
    for e in events:
        t = _sms_phrase(_clean_text(e.get('title') or ''))
        if t:
            parts.append(t)
    # Same-title dedupe (an emailed item and a texted one can both exist).
    seen, uniq = set(), []
    for t in parts:
        k = re.sub(r'[^a-z0-9]+', '', t.lower())
        if k and k not in seen:
            seen.add(k)
            uniq.append(t)

    if not uniq:
        return (f"{label} looks clear. Nothing in your digest needs "
                f"anything from you.")
    if len(uniq) == 1:
        return f"{label}: {uniq[0]}."
    if len(uniq) == 2:
        return f"{label}: {uniq[0]} and {uniq[1]}."
    return f"{label}: " + ', '.join(uniq[:-1]) + f", and {uniq[-1]}."


def _clean_text(s: str) -> str:
    return re.sub(r'\s+', ' ', (s or '')).strip()


def _grounded(date_str: str, received_iso: str, body_text: str) -> bool:
    """FAIL-CLOSED wrapper around date_provenance.date_in_source for the SMS
    auto-commit gate (principal gate 2026-07-19). date_in_source is fail-OPEN
    by design for its digest use; here an unverifiable date must mean ASK,
    never commit: empty date, empty anchor timestamp, or any error => False."""
    try:
        d = (date_str or '').strip()
        if not d or not (received_iso or '').strip() or not (body_text or '').strip():
            return False
        return bool(date_provenance.date_in_source(d, received_iso, body_text))
    except Exception:
        return False


def _split_grounded(parsed: dict, body_text: str, received_iso: str):
    """Split the parsed payload PER ITEM (principal gate 2026-07-19: a single
    grounded date must not sweep ungrounded siblings into an auto-commit).
    Returns (grounded, held) — two payload dicts in the parser's shape.
    Events/actions with a grounded date go to `grounded`; everything else
    (dateless items, unverifiable dates) goes to `held` for the YES flow.
    Any unexpected error routes the WHOLE payload to held (ask, never guess)."""
    try:
        g = {'events': [], 'action_items': []}
        h = {'events': [], 'action_items': []}
        for ev in (parsed.get('events') or []):
            (g if _grounded(ev.get('date'), received_iso, body_text)
             else h)['events'].append(ev)
        for it in (parsed.get('action_items') or []):
            (g if _grounded(it.get('deadline'), received_iso, body_text)
             else h)['action_items'].append(it)
        # Schedule changes (founder pilot 2026-07-19: "half day of camp
        # Tuesday" is a schedule_change, a bucket this gate ignored, so it
        # vanished through every branch). Same grounding rule on its date.
        g['schedule_changes'] = []
        h['schedule_changes'] = []
        for sc in (parsed.get('schedule_changes') or []):
            (g if _grounded(sc.get('date'), received_iso, body_text)
             else h)['schedule_changes'].append(sc)
        # items_to_bring: the 4th parser bucket (same vanish-class). Usually
        # dateless -> held for YES; a dated one grounds like an action.
        g['items_to_bring'] = []
        h['items_to_bring'] = []
        for it in (parsed.get('items_to_bring') or []):
            (g if _grounded(it.get('deadline') or it.get('date'),
                            received_iso, body_text)
             else h)['items_to_bring'].append(it)
        for k, v in parsed.items():
            if k not in ('events', 'action_items', 'schedule_changes',
                         'items_to_bring'):
                g[k] = v
        return g, h
    except Exception:
        return ({'events': [], 'action_items': [], 'schedule_changes': []},
                dict(parsed or {}))


def _lead_title(parsed: dict) -> str:
    """The single item we name in the confirmation reply (never enumerate all —
    the digest carries the rest). Events lead; else the first action task."""
    for ev in (parsed.get('events') or []):
        t = (ev.get('title') or '').strip()
        if t:
            return t
    for sc in (parsed.get('schedule_changes') or []):
        t = (sc.get('change') or '').strip()
        if t:
            return t
    for it in (parsed.get('action_items') or []):
        t = (it.get('task') or '').strip()
        if t:
            return t
    return 'your item'


def _count_items(parsed: dict) -> int:
    """Count EVERY bucket. Events + action_items alone undercounted: a
    schedule change or a bring-item is a thing we're about to add, and the
    count drives "N things" and the them/that pronoun (gallery, 2026-07-27).
    """
    return sum(len(parsed.get(k) or []) for k in
               ('events', 'action_items', 'schedule_changes',
                'items_to_bring'))


def _lead_date_label(parsed: dict) -> str:
    """Human date for the LEAD item, e.g. 'Tuesday, July 21' (founder
    2026-07-19: 'when you confirm what you're adding, please include the
    date' — it also lets the parent catch a wrong date instantly, right in
    the thread). Empty string when the lead item is dateless or unparseable
    (never guess a date into the reply)."""
    try:
        from datetime import datetime as _dt
        for bucket, field in (('events', 'date'),
                              ('schedule_changes', 'date'),
                              ('action_items', 'deadline')):
            for it in (parsed.get(bucket) or []):
                if (it.get('title') or it.get('change') or it.get('task')
                        or '').strip():
                    raw = (it.get(field) or '').strip()[:10]
                    if not raw:
                        return ''
                    d = _dt.strptime(raw, '%Y-%m-%d')
                    return f"{d.strftime('%A')}, {d.strftime('%B')} {d.day}"
        return ''
    except Exception:
        return ''


_ITEM_BUCKETS = (
    ('action_items', ('task', 'title'), 'deadline'),
    ('events', ('title', 'event', 'name'), 'date'),
    ('schedule_changes', ('change', 'title'), 'date'),
    ('items_to_bring', ('item', 'title'), 'deadline'),
)


# 'ok'/'okay'/'sure'/'yep' are NOT here — _is_yes already claims them
# earlier in the chain (an attempt to commit a held payload), and its own
# nothing-pending fallback is already a sane message. This set is only the
# words that mean NOTHING but "closing the loop," with no other meaning
# anywhere else in the routing chain.
# ---- FRUSTRATION ----------------------------------------------------------
# "this doesn't work" got the generic parse-failure reply: an instruction
# to try a photo of a flyer, aimed at someone telling us we're broken.
# Tone-deaf, and worse, it threw away the single most valuable signal a
# beta user can send. A complaint is a product report — acknowledge it
# honestly and get it in front of the founder the same minute.
_FRUSTRATION_RE = re.compile(
    r"(does\s?n'?t|do\s?n'?t|not)\s+work|"
    r"\bnot\s+working\b|\bisn'?t\s+working\b|"
    r"\b(this|it|that)\s+is\s+(broken|useless|terrible|wrong|annoying)|"
    r"\byou'?re\s+(broken|wrong|useless)|"
    r"\bmakes?\s+no\s+sense\b|"
    r"\bwhy\s+(did|does|is|are|isn'?t|doesn'?t)\s+(you|it|this|that)\b|"
    r"\bthat'?s\s+(wrong|not\s+right)\b|"
    r"\bstill\s+(broken|wrong|not)\b|"
    r"\bwrong\s+(date|day|kid|time)\b|"
    # "that date is wrong" — noun-first order. A wrong-date report is the
    # single most valuable complaint this product can receive, so it must
    # not fall through to the parser.
    r"\b(date|day|kid|time|item|event)\s+is\s+wrong\b|"
    r"\b(that|this)\s+is\s?n'?t\s+(right|correct)\b", re.I)

REPLY_FRUSTRATION = (
    "Sorry, that's on me. I've flagged this so a human sees exactly what "
    "happened. If something's missing, text me the details and I'll get "
    "it in.")


def _looks_frustrated(text: str) -> bool:
    return bool(_FRUSTRATION_RE.search(text or ''))


def _alert_founder_frustration(user, body_text: str, log) -> None:
    """Put the complaint in front of the founder immediately. Fail-soft:
    a mail error must never change what the parent gets back."""
    try:
        import notifications
        who = (user or {}).get('email') or 'unknown user'
        notifications.send_alert_email(
            subject='DailyNest SMS: a user said something is wrong',
            body=(f"{who} texted:\n\n  {(body_text or '').strip()[:400]}\n\n"
                  "They got the acknowledgement reply.\n"
                  "Next step: review this complaint and decide whether the "
                  "customer needs personal help.\n"
                  f"Work record: {FOUNDER_WORK_RECORD_URL}"))
    except Exception as e:                            # noqa: BLE001
        log(f"frustration alert failed (non-fatal): {type(e).__name__}: {e}")


# ---- OPT-OUT INTENT -------------------------------------------------------
# Twilio Advanced Opt-Out only auto-handles the EXACT carrier keywords
# (STOP, STOPALL, UNSUBSCRIBE, CANCEL, END, QUIT). A parent who types
# "stop texting me" or "take me off this list" got the couldn't-find-a-date
# reply AND stayed subscribed — found by the inbound reply audit,
# 2026-07-30. Anyone asking to be left alone must be, in plain words,
# whether or not they guessed the magic keyword.
_CARRIER_STOP_WORDS = frozenset({
    'stop', 'stopall', 'unsubscribe', 'cancel', 'end', 'quit', 'revoke',
    'optout', 'opt out',
})
_STOP_INTENT_RE = re.compile(
    r"stop\s+(texting|messaging|sending|the\s+texts?)|"
    r"take\s+me\s+off|"
    r"(don'?t|do\s+not)\s+(text|message)\s+me|"
    r"no\s+more\s+texts?|"
    r"leave\s+me\s+alone|"
    r"remove\s+(me|my\s+number)|"
    r"unsubscribe\s+me", re.I)

REPLY_OPTED_OUT = ("You're unsubscribed. No more texts from DailyNest. "
                   "Your email digest is unchanged.")


def _is_carrier_stop(text: str) -> bool:
    """The EXACT keywords Twilio itself intercepts. We mirror the opt-out
    into our own records so the nightly tick agrees with Twilio, but we
    send NO reply — Twilio already sends its own confirmation, and a
    second one would be a duplicate."""
    return (text or '').strip().lower().rstrip('.!,') in _CARRIER_STOP_WORDS


def _asks_to_stop(text: str) -> bool:
    """Plain-English opt-out intent that Twilio does NOT catch."""
    return bool(_STOP_INTENT_RE.search(text or ''))


# HELP/INFO are also intercepted and answered BY TWILIO. We must not reply
# (that would double-text), and must not treat them as an opt-out either.
_CARRIER_HELP_WORDS = frozenset({
    'help', 'info', 'start', 'unstop',
})


def _is_carrier_help(text: str) -> bool:
    return (text or '').strip().lower().rstrip('.!?,') in _CARRIER_HELP_WORDS


# An iPhone tapback on an SMS thread arrives as a literal TEXT message
# ("Liked \u201cWater Day tomorrow!\u201d"). Running it through extraction
# produced the couldn't-find-anything reply for what was really a thumbs-up
# on our own text — found by the inbound reply audit, 2026-07-30.
_TAPBACK_RE = re.compile(
    r'^(liked|loved|laughed at|emphasized|questioned|disliked)\s+[\u201c"]',
    re.I)

# Nothing but emoji / punctuation. Same class: no content, so the honest
# answer is silence, not an apology for finding nothing.
_NO_WORDS_RE = re.compile(r'^[\W_]+$', re.UNICODE)


def _is_reaction_or_noise(text: str) -> bool:
    t = (text or '').strip()
    if not t:
        return False
    if _TAPBACK_RE.match(t):
        return True
    # No letters or digits anywhere = emoji, punctuation, or a stray tap.
    return bool(_NO_WORDS_RE.match(t)) and not any(c.isalnum() for c in t)


# "hi" / "who is this?" / "wrong number" deserve a real orientation, not a
# failed-parse apology. Someone confused about who is texting them should
# be told, not handed instructions for a product they don't recognize.
_GREETING_WORDS = frozenset({
    'hi', 'hello', 'hey', 'hi there', 'hello?', 'hey there', 'yo',
})
_IDENTITY_RE = re.compile(
    r"who\s+(is\s+)?(this|dis)|what\s+is\s+this|wrong\s+number|"
    r"who\s+are\s+you|why\s+(do|are)\s+you\s+(keep\s+)?text", re.I)

REPLY_ORIENT = (
    "This is DailyNest. I text you the night before your kid needs "
    "something, and you can text me flyers or reminders to add to your "
    "digest. Ask me \"what's happening tomorrow\" any time. Reply STOP to "
    "opt out.")


def _needs_orientation(text: str) -> bool:
    t = (text or '').strip().lower().rstrip('.!?,')
    return t in _GREETING_WORDS or bool(_IDENTITY_RE.search(text or ''))


_CLOSER_WORDS = frozenset({
    'thanks', 'thank you', 'thanks!', 'thank you!', 'ty', 'thx', 'tysm',
    'k', 'kk', 'got it', 'gotcha', 'sounds good', 'perfect',
    'great', 'cool', 'np', 'no problem', "you're welcome", 'yw', 'good',
    'nice', 'awesome', 'appreciate it', 'appreciated', 'much appreciated',
    'lol', 'haha', 'hahaha', 'ha', 'lmao', 'amazing', 'love it', 'yay',
})


def _is_conversational_closer(text: str) -> bool:
    """A bare courtesy closer with nothing to extract — "Thanks.", "Ok!",
    "Got it" — said after a prior exchange. Founder screenshot, 2026-07-29:
    replying "Thanks." to a question-deferral got back "Hmm, I couldn't
    find a date or to-do in that one," which reads as if she'd done
    something wrong. Nobody expects a reply to "thanks" in a normal text
    thread, and running it through extraction can only produce a
    confusing apology for finding nothing — there was never anything to
    find. Deliberately strict (exact match after stripping punctuation),
    same discipline as _is_undo: "thanks, also don't forget the library
    books" carries real content and must fall through to parsing."""
    raw = (text or '').strip().lower().rstrip('.!,')
    return raw in _CLOSER_WORDS


def _is_undo(text: str) -> bool:
    """A bare UNDO (or the obvious synonyms). Deliberately strict: only a
    one-or-two-word message counts, so "undo the cupcakes one" flows
    through as a fresh message rather than nuking the batch."""
    raw = (text or '').strip().lower().strip('.!,')
    return raw in ('undo', 'undo that', 'nevermind', 'never mind',
                   'cancel that', 'remove them', 'remove it', 'delete them')


# Answers to "Which kid?" that mean "not a kid / leave it as is". Founder
# 2026-07-30 tested exactly this ("I was seeing what would happen if I
# didn't want it to be for a specific kid") and got the couldn't-find-
# anything reply. The item was already committed, so the only thing broken
# was our failure to understand a perfectly reasonable answer.
_NOT_A_KID_ANSWERS = frozenset({
    'neither', 'none', 'no one', 'noone', 'nobody', 'not a kid', 'na',
    'n/a', 'me', 'mine', "it's me", 'its me', 'for me', 'myself',
    'just me', 'us', 'family', 'no kid', 'not for a kid', 'both of us',
})


def _is_not_a_kid_answer(text: str) -> bool:
    raw = (text or '').strip().lower().strip('.!,?')
    raw = re.sub(r"^(it'?s|its|for|that'?s|thats)\s+", '', raw).strip()
    return raw in _NOT_A_KID_ANSWERS


_ALL_KIDS_ANSWERS = frozenset({
    'both', 'both kids', 'both of them', 'both my kids', 'both of my kids',
    'them both', 'all', 'all kids', 'all of them', 'all my kids',
    'all of my kids', 'the kids', 'my kids', 'everyone', 'every kid',
    'each of them', 'each kid',
})

# Connectors allowed between kid names in a compound answer ("Jack and
# Lucie", "jack & lucie", "Jack, Lucie", "jack+lucie").
_KID_JOIN_RE = re.compile(r'\s*(?:,|\band\b|&|\+)\s*', re.IGNORECASE)


def _match_kid_reply(text: str, kids: list):
    """Is this whole message an answer to "Which kid?" -- one registered
    first name, several joined by and/&/+/comma, or a generic "both"/"all"
    phrase meaning every registered kid?

    Tolerates "Jack", "jack.", "it's Jack", "for Jack", "Lucie!" (single),
    "Jack and Lucie" / "jack&lucie" (compound -- red-team 2026-08-03: the
    prompt literally says "Reply Jack or Lucie" and the natural answer
    naming both was apologized at), and "both"/"all of them" etc. Multi-kid
    answers come back comma-joined in HER order -- the digest's kid-pill
    renderer already splits on comma, same convention as email items.

    Deliberately whole-message-only and exact-names-only: a compound reply
    carrying any word that is NOT a registered name or a connector ("Both
    kids, and it's not tie-dye day"; "call Jack the plumber") is real
    content and must fall through to fresh parsing rather than be eaten."""
    raw = (text or '').strip().lower().strip('.!,')
    raw = re.sub(r"^(it'?s|its|for|that'?s|thats)\s+", '', raw).strip()
    if not raw:
        return None
    if kids and raw in _ALL_KIDS_ANSWERS:
        return ','.join(kids)
    by_lower = {k.lower(): k for k in (kids or [])}
    if raw in by_lower:
        return by_lower[raw]
    # Compound: every token must be a registered name; connectors only.
    parts = [p.strip().strip('.!,') for p in _KID_JOIN_RE.split(raw)
             if p.strip().strip('.!,')]
    if len(parts) >= 2 and all(p in by_lower for p in parts):
        seen, named = set(), []
        for p in parts:
            if p not in seen:
                seen.add(p)
                named.append(by_lower[p])
        return ','.join(named)
    return None


def _stored_parsed_for_source(db, owner_uid, source_id) -> dict:
    """Rebuild a minimal parsed-shaped dict from the rows that ACTUALLY
    landed for one inbound message, so the confirmation reply (count,
    item names, 'First up') describes stored reality -- not the pre-insert
    dict, which can still list an item the DB deduped away (red-team
    2026-08-03: 'First up: Open House' named the one item that did NOT
    newly land). Returns {} on any error so callers can fall back."""
    try:
        with db._connection() as conn:
            evs = conn.execute(
                "SELECT title, start_time, child_name FROM pending_events "
                "WHERE user_id = ? AND source_email_id = ? "
                "AND hidden_at IS NULL",
                (owner_uid, source_id)).fetchall()
            acts = conn.execute(
                "SELECT task, deadline, child_name FROM action_items "
                "WHERE user_id = ? AND source_email_id = ? "
                "AND hidden_at IS NULL",
                (owner_uid, source_id)).fetchall()
        return {
            'events': [{'title': r[0], 'date': r[1] or '',
                        'child': r[2] or ''} for r in evs],
            'action_items': [{'task': r[0], 'deadline': r[1] or '',
                              'child': r[2] or ''} for r in acts],
            'schedule_changes': [], 'items_to_bring': [],
        }
    except Exception:
        return {}


_MISSING_KID_VALUES = frozenset({'', 'family', 'unknown', 'both'})


def _inherit_kid_from_prior_send(db, owner_uid, source_id, parsed) -> str:
    """When a re-texted batch deduped against rows from an EARLIER send
    that already carry one uniform kid answer, return that answer so the
    caller can stamp it on this message's new rows instead of re-asking
    "Which kid?" (founder 2026-08-03: re-sent the same flyer screenshot,
    was asked the question she'd already answered "Both" to).

    Precision-first: looks only at this batch's deduped-away siblings
    (parsed items whose title did NOT newly store), matches them to
    existing SMS-sourced rows on the same date by title words, and
    returns a kid ONLY when every match agrees on one real, non-generic
    value. Any ambiguity -> None (caller asks, today's behavior)."""
    try:
        from database import _normalize_event_title as _norm
    except Exception:
        return None
    stored = _stored_parsed_for_source(db, owner_uid, source_id) or {}
    stored_norms = {
        _norm(it.get('title') or '') for it in stored.get('events', [])
    } | {_norm(it.get('task') or '') for it in stored.get('action_items', [])}
    found = set()
    try:
        with db._connection() as conn:
            for key, fields, datef in (
                    ('events', ('title',), 'date'),
                    ('action_items', ('task',), 'deadline'),
                    ('schedule_changes', ('change',), 'date')):
                for it in (parsed.get(key) or []):
                    if not isinstance(it, dict):
                        continue
                    txt = next((it.get(f) for f in fields
                                if (it.get(f) or '').strip()), '') or ''
                    d = (it.get(datef) or '').strip()[:10]
                    if not txt or not d or _norm(txt) in stored_norms:
                        continue          # newly stored, not a deduped twin
                    words = _content_words_sms(txt)
                    if not words:
                        continue
                    for table, tcol, dcol in (
                            ('pending_events', 'title', 'start_time'),
                            ('action_items', 'task', 'deadline')):
                        rows = conn.execute(
                            f"SELECT {tcol}, child_name FROM {table} "
                            f"WHERE user_id = ? AND source_email_id LIKE 'sms-%' "
                            f"AND source_email_id != ? AND {dcol} LIKE ? "
                            f"AND hidden_at IS NULL AND dismissed_at IS NULL",
                            (owner_uid, source_id, d + '%')).fetchall()
                        for ttl, kid in rows:
                            other = _content_words_sms(ttl or '')
                            if not other:
                                continue
                            overlap = len(words & other) / max(
                                len(words), len(other))
                            if overlap < 0.5:
                                continue
                            if (kid or '').strip().lower() in _MISSING_KID_VALUES:
                                return None   # a prior twin is unanswered too
                            found.add(kid.strip())
    except Exception:
        return None
    return found.pop() if len(found) == 1 else None


def _all_grounded_dates_past(grounded: dict, tz_name: str = None) -> bool:
    """True when the committed-path items ALL carry dates strictly before
    today (her tz) -- the old-flyer case. At least one dated item required;
    any today-or-future date, or any undated item, returns False. Drives
    the honest past-date reply instead of a false "already in your
    digest" (red-team 2026-08-03)."""
    try:
        from time_utils import today_iso
        today = today_iso(tz_name or 'America/New_York')
    except Exception:
        return False
    dates = []
    for key, field in (('events', 'date'), ('schedule_changes', 'date'),
                       ('action_items', 'deadline'),
                       ('items_to_bring', 'deadline')):
        for it in (grounded.get(key) or []):
            if not isinstance(it, dict):
                continue
            d = (it.get(field) or '').strip()[:10]
            if not d:
                return False          # an undated item isn't "past"
            dates.append(d)
    return bool(dates) and all(d < today for d in dates)


def _other_kidless_sms_source(db, owner_uid, exclude_source):
    """(source_email_id, title) of the most recent SMS-minted row still
    MISSING a kid, excluding `exclude_source` (pass None to search all).
    Backs the multi-flyer kid-answer flow (red-team 2026-08-03): when two
    texted flyers both asked "Which kid?", a single name answer should
    land on one and the OTHER should be asked about again -- never
    silently left blank. 48h window, same recency tie-break discipline as
    _latest_sms_source. Returns (None, None) when nothing qualifies."""
    try:
        with db._connection() as conn:
            q = ("SELECT source_email_id, title FROM ("
                 "  SELECT source_email_id, task AS title, created_at,"
                 f"         {_tie(db, 'item_id')} AS rid, child_name"
                 "    FROM action_items"
                 "   WHERE user_id = ? AND source_email_id LIKE 'sms-%'"
                 "     AND hidden_at IS NULL AND dismissed_at IS NULL"
                 "     AND created_at >= ?"
                 "  UNION ALL"
                 "  SELECT source_email_id, title, created_at,"
                 f"         {_tie(db, 'event_id')} AS rid, child_name"
                 "    FROM pending_events"
                 "   WHERE user_id = ? AND source_email_id LIKE 'sms-%'"
                 "     AND hidden_at IS NULL AND dismissed_at IS NULL"
                 "     AND created_at >= ?"
                 ") AS sms_rows WHERE (child_name IS NULL OR child_name = ''"
                 "         OR lower(child_name) IN ('family','unknown','both'))"
                 "  AND (? IS NULL OR source_email_id != ?)"
                 " ORDER BY created_at DESC, rid DESC LIMIT 1")
            since = db_portable.utc_stamp(days=2)
            row = conn.execute(q, (owner_uid, since, owner_uid, since,
                                   exclude_source, exclude_source)).fetchone()
        return (row[0], row[1]) if row else (None, None)
    except Exception:
        return (None, None)


def _latest_sms_source(db, owner_uid):
    """source_email_id of the most recent SMS-minted item for this user —
    the message the 'Which kid?' question was about."""
    try:
        with db._connection() as conn:
            # created_at has ONE-SECOND resolution, so two texts in the
            # same second tie and the sort picks arbitrarily — a test
            # caught UNDO reversing the OLDER batch (2026-07-28). rowid is
            # monotonic per table, so it breaks the tie by true insert
            # order. Both this and the kid-attribution reply depend on
            # getting "latest" right.
            row = conn.execute(
                "SELECT source_email_id FROM ("
                f"  SELECT source_email_id, created_at, {_tie(db, 'item_id')} AS rid"
                "    FROM action_items"
                "   WHERE user_id = ? AND source_email_id LIKE 'sms-%'"
                "  UNION ALL"
                f"  SELECT source_email_id, created_at, {_tie(db, 'event_id')} AS rid"
                "    FROM pending_events"
                "   WHERE user_id = ? AND source_email_id LIKE 'sms-%'"
                ") AS sms_rows ORDER BY created_at DESC, rid DESC LIMIT 1",
                (owner_uid, owner_uid)).fetchone()
        return row[0] if row else None
    except Exception:
        return None


def _latest_sms_source_with_age(db, owner_uid):
    """(source_email_id, minutes_old) for the most recent SMS-minted item,
    or (None, None). Same latest-wins tie-break as _latest_sms_source; also
    returns how long ago it landed, since a free-text correction is only
    plausible shortly after the item that prompted it -- an unrelated
    message hours later should never be reinterpreted as a correction."""
    try:
        with db._connection() as conn:
            row = conn.execute(
                "SELECT source_email_id, created_at FROM ("
                f"  SELECT source_email_id, created_at, {_tie(db, 'item_id')} AS rid"
                "    FROM action_items"
                "   WHERE user_id = ? AND source_email_id LIKE 'sms-%'"
                "  UNION ALL"
                f"  SELECT source_email_id, created_at, {_tie(db, 'event_id')} AS rid"
                "    FROM pending_events"
                "   WHERE user_id = ? AND source_email_id LIKE 'sms-%'"
                ") AS sms_rows ORDER BY created_at DESC, rid DESC LIMIT 1",
                (owner_uid, owner_uid)).fetchone()
        if not row:
            return None, None
        src, created_at = row[0], row[1]
        try:
            created = datetime.strptime(str(created_at)[:19],
                                        '%Y-%m-%d %H:%M:%S')
            age_minutes = (datetime.utcnow() - created).total_seconds() / 60.0
        except Exception:
            age_minutes = None
        return src, age_minutes
    except Exception:
        return None, None


# ---------------------------------------------------------------------------
# Free-text correction classifier (Bug B, 2026-08-02, flag-gated)
# ---------------------------------------------------------------------------

CORRECTION_WINDOW_MINUTES = 30
CORRECTION_MAX_CHARS = 200

_CORRECTION_SYSTEM_PROMPT = """You help fix mistakes in a parent's just-texted-in reminder or event. You are shown the CURRENT item(s) DailyNest just saved from her last message, and the NEW message that arrived right after. Decide what she wants.

"rename": she is correcting the title/name of the item (examples: "it's not tie dye day, it's just called X", "actually it's called X", "typo, should be X"). Reply with the corrected title using HER wording -- never invent details she did not say.

"remove": she wants the item deleted entirely (examples: "remove that", "delete it", "ignore that one", "that's wrong, get rid of it").

"none": her message is NOT a correction to the shown item(s) -- a new note, a question, a reply to something unrelated, or genuinely ambiguous. When in doubt, choose "none": a missed correction just falls through to normal handling, but a wrong rename/remove touches real data.

Reply with ONLY a JSON object, nothing else:
{"action": "rename", "new_title": "the corrected title"}
{"action": "remove"}
{"action": "none"}
"""


def _looks_like_correction_candidate(text: str) -> bool:
    """Cheap pre-filter before spending a model call: a correction is
    always short. A long message (a forwarded flyer, a multi-item note) is
    never a one-line fix to something just texted in."""
    raw = (text or '').strip()
    return bool(raw) and len(raw) <= CORRECTION_MAX_CHARS


def _correction_model() -> str:
    try:
        import yaml
        return (yaml.safe_load(open('config.yaml')).get('claude', {})
               .get('model')) or 'claude-sonnet-4-6'
    except Exception:
        return 'claude-sonnet-4-6'


def _correction_client():
    try:
        return llm_client.make_client(
            timeout=llm_client.client_timeout(30.0))
    except Exception as e:                                # noqa: BLE001
        print(f"[sms-correction] client unavailable (skip): "
              f"{type(e).__name__}")
        return None


def _classify_correction(client, model: str, current_items: list,
                         body_text: str, caller: str = 'sms_correction',
                         user_id=None) -> dict:
    """ONE narrow, tight-schema model call: is this free-text message a
    correction (rename/remove) to the item(s) just texted in, or an
    unrelated new message? Fail-open to {'action': 'none'} on ANY error --
    the fallback is always "treat as a fresh message", today's behavior,
    so a classify failure can never block or corrupt anything."""
    if not client or not current_items:
        return {'action': 'none'}
    try:
        lines = [
            f"- {it.get('kind', 'item')}: \"{it.get('title', '')}\" "
            f"(date: {it.get('date') or 'none'}, "
            f"kid: {it.get('child_name') or 'unattributed'})"
            for it in current_items
        ]
        user_message = ("CURRENT ITEM(S):\n" + "\n".join(lines) +
                        f"\n\nHER NEW MESSAGE:\n\"{body_text}\"")
        resp = client.messages.create(
            model=model, max_tokens=200,
            system=_CORRECTION_SYSTEM_PROMPT,
            messages=[{"role": "user", "content": user_message}])
        try:
            from claude_usage import log as _log_claude
            _log_claude(resp, caller=caller, model=model, user_id=user_id)
        except Exception:
            pass
        text = llm_client.response_text(resp)
        from judgment_layer import _extract_json_object
        obj = _extract_json_object(text) or {}
        action = (obj.get('action') or 'none').strip().lower()
        if action not in ('rename', 'remove', 'none'):
            action = 'none'
        return {'action': action,
                'new_title': (obj.get('new_title') or '').strip()}
    except Exception as e:                                # noqa: BLE001
        print(f"[sms-correction] classify failed (fail-open to none): "
              f"{type(e).__name__}: {e}")
        return {'action': 'none'}


def _kid_names(db, owner_uid) -> list:
    """Registered first names for this household, in roster order."""
    try:
        out = []
        for c in (db.get_user_children(owner_uid) or []):
            n = ((c.get('name') or '').split() or [''])[0].strip()
            if n:
                out.append(n)
        return out
    except Exception:
        return []


_UNKNOWN_KIDS = ('', 'family', 'unknown', 'both', 'n/a', 'none')


def _items_missing_kid(parsed: dict) -> list:
    """Items with no resolved kid. 'Family'/'Unknown' count as missing —
    they are the parser's way of saying it could not tell."""
    out = []
    for key, _fields, _date in _ITEM_BUCKETS:
        for it in (parsed.get(key) or []):
            if isinstance(it, dict) and (
                    it.get('child') or '').strip().lower() in _UNKNOWN_KIDS:
                out.append(it)
    return out


def _autofill_single_kid(db, owner_uid, parsed: dict) -> int:
    """One kid in the household means 'which kid' has an obvious answer —
    assign it rather than asking or rendering pill-less (founder
    2026-07-28). Returns how many items were filled."""
    kids = _kid_names(db, owner_uid)
    if len(kids) != 1:
        return 0
    missing = _items_missing_kid(parsed)
    for it in missing:
        it['child'] = kids[0]
    return len(missing)


_FIRST_PERSON_RE = re.compile(r'\b(my|mine|myself)\b', re.I)


def _all_items_first_person(parsed: dict) -> bool:
    """True when EVERY extracted item is framed as the parent's own ("my
    dry cleaning", "my dentist"). Deliberately requires ALL of them, so a
    mixed note still gets the question."""
    texts = []
    for key, fields in (('events', ('title',)),
                        ('schedule_changes', ('change',)),
                        ('action_items', ('task',)),
                        ('items_to_bring', ('item',))):
        for it in (parsed.get(key) or []):
            if isinstance(it, dict):
                t = next((it.get(f) for f in fields if it.get(f)), '')
                if t:
                    texts.append(t)
    return bool(texts) and all(_FIRST_PERSON_RE.search(t) for t in texts)


def _kid_question(db, owner_uid, parsed: dict) -> str:
    """Optional tag-on asking which kid an item belongs to.

    Founder 2026-07-28: unlike the confirm-ask we removed ("of course I
    want it in my digest"), this one buys real information we cannot
    derive — it drives the kid pill, routing, and the per-kid timeline.
    It NEVER blocks: the item is already committed when this is appended,
    so ignoring it costs nothing. Only asked when the household has 2+
    kids and something actually lacks one."""
    kids = _kid_names(db, owner_uid)
    if len(kids) < 2 or not _items_missing_kid(parsed):
        return ''
    # Don't ask whose kid the parent's OWN errand is. "remind me to pick up
    # my dry cleaning" is hers, and asking "Which kid?" about it reads as
    # if we weren't listening (founder 2026-07-30). First-person framing on
    # every item is a narrow, deterministic signal — no guessing about
    # topic, just who she said it was for.
    if _all_items_first_person(parsed):
        return ''
    # Advertise the collective answer: _match_kid_reply accepts "both"/
    # "all", and for the most common multi-kid content (spirit day, snow
    # day) it's the LIKELIEST answer -- hiding it made a working path look
    # like a lucky guess (design review 2026-08-03).
    if len(kids) == 2:
        choices = f"{kids[0]}, {kids[1]}, or both"
    else:
        choices = ', '.join(kids) + ", or all"
    return f" Which kid? Reply {choices}."


def _collapse_cross_bucket_dupes(parsed: dict) -> int:
    """Drop items that restate another item in a different bucket.

    Founder screenshot 2026-07-27: a two-line note produced FOUR items —
    the parser emitted each thing as an action_item ("Bring cupcakes for
    Ethical Culture bake sale") AND as an items_to_bring ("Cupcakes"). The
    reply then said "4 things ... plus 1 more", and her question about the
    phantom couldn't be answered sensibly.

    Rule: when one item's content words are a SUBSET of another's and their
    dates agree (or the shorter has none), the shorter is a restatement —
    keep the richer one. Only collapses across DIFFERENT buckets; two real
    to-dos in one bucket are never touched. Returns how many were dropped.
    """
    entries = []   # (bucket, index, words, date, length)
    for key, fields, date_field in _ITEM_BUCKETS:
        for i, it in enumerate(parsed.get(key) or []):
            if not isinstance(it, dict):
                continue
            title = next((it.get(f) for f in fields
                          if (it.get(f) or '').strip()), '') or ''
            words = _content_words_sms(title)
            if words:
                entries.append((key, i, words,
                                (it.get(date_field) or '').strip(),
                                len(title)))

    drop = set()
    for a in entries:
        for b in entries:
            if a[0] == b[0] or (a[0], a[1]) in drop or (b[0], b[1]) in drop:
                continue
            dates_agree = (not a[3] or not b[3] or a[3] == b[3])
            # (i) a is a restatement of b when a's words are contained in
            # b's and b is the richer phrasing ("Cupcakes" inside "Bring
            # cupcakes for the bake sale"). Scoped to items_to_bring as the
            # shorter side ONLY (founder incident 2026-08-02): a longer
            # action_item that merely MENTIONS an event's name as context
            # ("Sign up to volunteer... at Fall Harvest Festival") is not a
            # restatement of that event -- it's a different fact that
            # happens to reference it. The unscoped version deleted "Fall
            # Harvest Festival" outright because its 3 words all appeared
            # inside the longer, unrelated dunk-tank action item. A bring
            # item ("Cupcakes") never carries an independent fact the way
            # an event or another action does, so it alone is safe to fold.
            if (a[2] < b[2] and a[4] < b[4] and dates_agree
                    and a[0] == 'items_to_bring'):
                drop.add((a[0], a[1]))
                break
            # (ii) An EVENT and its own SCHEDULE_CHANGE on the same date are
            # one real thing described twice ("Soccer Practice, Riverside
            # Field 4" + "Soccer practice moved from usual day", founder
            # screenshot 2026-07-27). Neither contains the other, so the
            # subset rule misses it. Requires a REAL shared date (not just
            # compatible blanks) and 2+ shared content words; the shorter
            # phrasing goes. Never touches unrelated siblings: "Get shin
            # guards ready" shares only 'soccer' and survives.
            if ({a[0], b[0]} == {'events', 'schedule_changes'}
                    and a[3] and b[3] and a[3] == b[3]
                    and len(a[2] & b[2]) >= 2 and a[4] < b[4]):
                drop.add((a[0], a[1]))
                break

    if not drop:
        return 0
    for key, _f, _d in _ITEM_BUCKETS:
        items = parsed.get(key) or []
        if items:
            parsed[key] = [it for i, it in enumerate(items)
                           if (key, i) not in drop]
    return len(drop)


_PARENTHETICAL_RE = re.compile(r'\s*\([^)]*\)')
# A trailing " - Some Proper Noun" is the parser appending the venue for the
# DIGEST's benefit ("Last Day of Camp - Riverside Day Camp"). In a text it
# is noise: she just sent us the thing, she knows which camp.
# A dash is a strong signal the parser appended a venue, so 1+ capitalized
# words suffice. A PREPOSITION is weak — "Back to School Night" is an event
# NAME, not a venue — so require 3+ capitalized words there ("to Riverside
# Day Camp"). Caught by test_confident_dated_photo_commits_single, which
# turned into "Got it. Added: Back Fri Aug 14."
_TRAILING_VENUE_RE = re.compile(
    r"\s*(?:[-\u2013\u2014]\s*(?:[A-Z][\w'&.]*\s*){1,5}"
    r"|\b(?:to|at|from)\b\s*(?:[A-Z][\w'&.]*\s*){3,5})$")


def _sms_phrase(title: str, shared_tail: str = '', max_words: int = 9) -> str:
    """Turn a digest display title into a phrase fit for a sentence.

    First-principles rewrite 2026-07-28 (founder: "everything before asking
    which kid is still very low quality"). We used to paste the digest
    title in and cut it with an ellipsis, producing "Return completed
    medication form to... Mon Aug 3". A text message is a SENTENCE, so we
    shorten by removing what is redundant — parentheticals, the venue the
    parser appended, and any context shared with the other items — and if
    it is still long we cut at a CLAUSE boundary. Never emits "...".
    """
    t = _PARENTHETICAL_RE.sub('', title or '').strip()
    t = _TRAILING_VENUE_RE.sub('', t).strip(' ,;-')
    if shared_tail:
        low, tail_low = t.lower(), shared_tail.lower()
        if low.endswith(tail_low):
            t = t[:len(t) - len(shared_tail)].strip(' ,;-')
    words = t.split()
    if len(words) > max_words:
        # Prefer cutting at a clause boundary inside the budget.
        head = ' '.join(words[:max_words])
        for sep in (',', ' to ', ' for ', ' at ', ' with '):
            idx = head.rfind(sep)
            if idx > len(head) // 2:
                head = head[:idx]
                break
        t = head.strip(' ,;-')
    # Shortening can strand a preposition ("Return the medication form
    # to"). Drop it rather than let the date read as its object.
    t = re.sub(r'\s+\b(to|for|at|with|from|in|on|by)\b\s*$', '', t,
               flags=re.IGNORECASE).strip(' ,;-')
    return t


def _shared_tail(titles: list, min_words: int = 2) -> str:
    """The trailing phrase every title shares ("for Ethical Culture bake
    sale"). Said ONCE in the sentence instead of repeated per item."""
    cleaned = [_PARENTHETICAL_RE.sub('', t or '').strip().split()
               for t in titles if (t or '').strip()]
    if len(cleaned) < 2:
        return ''
    tail = []
    while True:
        i = len(tail) + 1
        if any(len(w) < i + 1 for w in cleaned):
            break
        candidate = cleaned[0][-i]
        if any(w[-i].lower() != candidate.lower() for w in cleaned):
            break
        tail.insert(0, candidate)
    phrase = ' '.join(tail) if len(tail) >= min_words else ''
    # Only factor out a tail that reads as a PHRASE when appended once
    # ("for Ethical Culture bake sale"). A bare noun ("Riverside Day
    # Camp") would dangle at the end of the sentence, so leave it in place
    # and let _sms_phrase drop it per item instead.
    if phrase and not re.match(r'^(for|at|to|with|from|in|on)\b', phrase,
                               re.IGNORECASE):
        return ''
    return phrase


def _sortable_date(value: str) -> str:
    """Sort key: real dates ascend; undated items sort last."""
    v = (value or '').strip()
    return v[:10] if v else '9999-99-99'


def _name_all(parsed: dict, tz_name: str = None, limit: int = 8) -> str:
    """Name EVERY item with its own date: "Bring cupcakes Mon Jul 27, Bring
    brownies Tue Jul 28".

    Founder 2026-07-27: "naming one of the items and '2 more' isn't helpful.
    First of all, it makes it seem like there are 3 total. There are only 2.
    Just name them." Naming them also makes a missing date VISIBLE (an item
    with no date shows bare), which is how "Monday wasn't resolved" surfaced
    at all. Only past `limit` do we fall back to counting the tail."""
    # 1. Collect (sort_key, raw_title, label, connector) for every item.
    rows = []
    for key, text_fields, date_field in _ITEM_BUCKETS:
        for it in (parsed.get(key) or []):
            if not isinstance(it, dict):
                continue
            title = next((it.get(f) for f in text_fields
                          if (it.get(f) or '').strip()), '') or ''
            if not title.strip():
                continue
            d = (it.get(date_field) or '').strip()
            label = _friendly_date(d, tz_name) if d else ''
            # A schedule change carries the NEW time in its own field; the
            # date field often has none. Without this the reply dropped the
            # whole point of "practice moves to Thursday, 5:30 not 5:00"
            # (founder 2026-07-27).
            new_time = _friendly_time(it.get('new_time') or '')
            if new_time and new_time not in label:
                label = f"{label}, {new_time}" if label else new_time
            clean_title, connector = _strip_trailing_when(title)
            rows.append((_sortable_date(d), clean_title, label, connector))
    if not rows:
        return ''

    # 2. CHRONOLOGICAL. Listing Aug 14 before Aug 3 is why the dates read
    #    as random (founder 2026-07-28); undated items sort last.
    rows.sort(key=lambda r: r[0])

    # 3. Say shared context ONCE instead of in every item.
    tail = _shared_tail([r[1] for r in rows])
    named = []
    for _sk, title, label, connector in rows:
        phrase = _sms_phrase(title, shared_tail=tail)
        joiner = f" {connector}" if (connector and label) else ''
        named.append(f"{phrase}{joiner} {label}".strip())

    # "plus N more" is BANNED in every surface (founder 2026-07-28).
    # Callers with >3 items use the count shape in _added_reply; this
    # overflow only guards pathological payloads, and it degrades to the
    # same approved shape rather than the banned phrase.
    if len(named) > limit:
        return (f"{len(named)} things, starting with "
                f"{named[0]}. They're all in your digest")
    listing = ', '.join(named)
    return f"{listing} {tail}".strip() if tail else listing


# Beyond this many items, reading every one back is worse than a count:
# she sent a long list precisely so she would not have to hold it in her
# head (founder 2026-07-28: "If it's a long list, we don't need to repeat
# all of them back. As long as we're certain it gets added.").
NAME_EVERY_ITEM_UP_TO = 3


def _count_stored_by_source(db, user_id, source_id, log=None) -> int:
    """TRUE count of rows actually persisted for one inbound message,
    queried straight from the DB rather than trusted from the pre-insert
    parsed dict. A dedup layer (cross-bucket collapse here, or the DB's
    own fuzzy-dedup inside add_action_item) can silently absorb an item
    into an existing row -- the parsed dict has no way to know that
    happened, so counting IT overstates what she actually got. Fail-open
    to None (caller keeps its old, over-claiming wording) rather than
    wrongly saying nothing was added."""
    try:
        with db._connection() as _c:
            return (
                _c.execute("SELECT COUNT(*) FROM pending_events "
                           "WHERE user_id = ? AND source_email_id = ?",
                           (user_id, source_id)).fetchone()[0]
                + _c.execute("SELECT COUNT(*) FROM action_items "
                             "WHERE user_id = ? AND source_email_id = ?",
                             (user_id, source_id)).fetchone()[0])
    except Exception as e:                            # noqa: BLE001
        if log:
            log(f"newly-stored check failed (non-fatal): {type(e).__name__}: {e}")
        return None


def _dated_items_listing_by_kind(parsed: dict, tz_name: str = None) -> list:
    """[(title, iso_date, is_event)] for every item that carries a date.

    is_event distinguishes the 'events' bucket for lead-selection priority.
    Founder screenshot 2026-08-02: an Oct 16 order-form deadline (an
    action_item) was named "First up" ahead of the Oct 17 Fall Harvest
    Festival (an event) it was actually about -- pure date-sort has no
    concept of which item she was actually told about. An event is always
    more reassuring proof of correct capture than an administrative
    deadline, so it leads regardless of which sorts earlier."""
    out = []
    for key, text_fields, date_field, is_event in (
            ('events', ('title', 'event', 'name'), 'date', True),
            ('schedule_changes', ('change', 'title'), 'date', False),
            ('action_items', ('task', 'title'), 'deadline', False),
            ('items_to_bring', ('item', 'title'), 'deadline', False)):
        for it in (parsed.get(key) or []):
            if not isinstance(it, dict):
                continue
            title = next((it.get(f) for f in text_fields
                          if (it.get(f) or '').strip()), '') or ''
            d = (it.get(date_field) or '').strip()
            if title and d:
                out.append((title.strip(), d, is_event))
    return out


def _added_reply(parsed: dict, tz_name: str = None,
                 n_override: int = None) -> str:
    raw_n = _count_items(parsed)
    n = n_override if n_override is not None else raw_n
    # If the true stored count disagrees with what the pre-insert dict
    # lists, naming every item by name is unsafe: a DB-level dedup layer
    # (add_action_item's fuzzy match, e.g.) can silently absorb one item
    # into an existing row with no way for this dict to know which one.
    # Fall back to the honest count+lead phrasing rather than an
    # "Added: A, B, C" enumeration that claims completeness it can't back
    # up (founder incident 2026-08-02: exactly this drift undercounted a
    # duplicate-absorbed action item).
    _count_disagrees = n_override is not None and n_override != raw_n
    if n > NAME_EVERY_ITEM_UP_TO or _count_disagrees:
        # Name the lead item so she can spot a wrong date immediately, and
        # count the rest. The digest carries the detail. An EVENT always
        # leads over an action item/deadline when both exist -- it's what
        # she was actually told about, not administrative fallout of it.
        rows = _dated_items_listing_by_kind(parsed, tz_name)
        soonest = ''
        if rows:
            event_rows = [r for r in rows if r[2]]
            lead_pool = sorted(event_rows or rows,
                               key=lambda r: _sortable_date(r[1]))
            title, d, _is_event = lead_pool[0]
            soonest = (f"{_sms_phrase(title)} "
                       f"{_friendly_date(d, tz_name)}").strip()
        if soonest:
            return (f"Got it, added {n} things. First up: {soonest}. "
                    f"They're all in your digest. Reply UNDO to remove "
                    f"them.")
        return (f"Got it, added {n} things. They're all in your digest. "
                f"Reply UNDO to remove them.")
    listing = _name_all(parsed, tz_name)
    if not listing:
        return REPLY_ADDED.format(title='that')
    return f"Got it. Added: {listing}."


def _reply(send_sms, user, body, log, result):
    """Send one reply via send_sms(force=True) so a direct response isn't
    swallowed by quiet hours. Still flag/opt-out checked inside send_sms.
    Fail-soft: a send error never breaks the webhook."""
    if not send_sms or not body:
        return
    # House rule: no em-dashes in customer copy, ever. Parser-built titles
    # carry them ("Bake Sale at Ethical Culture Fieldston School — Bring
    # Brownies", founder screenshot 2026-07-27), so scrub at the ONE
    # chokepoint every outbound reply passes through.
    body = (body.replace(' — ', ', ').replace('—', ', ')
                .replace(' – ', ', ').replace('–', ', '))
    body = re.sub(r'\s+', ' ', body).replace(' ,', ',').strip()
    try:
        send_sms(user.get('phone'), body, force=True)
        result['replied'] = True
        result['reply_body'] = body
    except Exception as e:                            # noqa: BLE001
        if log:
            log(f"reply send failed (non-fatal): {type(e).__name__}: {e}")


# ---------------------------------------------------------------------------
# Main entry
# ---------------------------------------------------------------------------

def process_inbound_sms(params: dict, db, *,
                        parser_factory=None,
                        fetch_media=None,
                        ocr=None,
                        send_sms=None,
                        log=None) -> dict:
    """Thin wrapper that LOGS every inbound message + its outcome.

    Until 2026-07-25 only our outbound replies were logged, so a failing
    capture ("Hmm, I couldn't find a date or to-do in that one") was
    undiagnosable from the admin log — no record of what arrived, whether a
    photo came with it, or whether the transcription produced anything. The
    row we write is privacy-scoped like every other sms_log row (phone
    last-4 + a 40-char preview) with the outcome status and media/ocr
    counters appended so the next failure is readable.
    """
    _diag = {}
    try:
        result = _process_inbound_sms(
            params, db, parser_factory=parser_factory,
            fetch_media=fetch_media, ocr=ocr, send_sms=send_sms, log=log,
            _diag=_diag)
    except Exception:
        _safe_log_inbound(db, params, {'status': 'exception'}, _diag)
        raise
    _safe_log_inbound(db, params, result, _diag)
    return result


def _safe_log_inbound(db, params, result, diag):
    """Write the inbound audit row. Never raises into the webhook."""
    try:
        media = (params.get('NumMedia') or '0').strip() or '0'
        bits = [str((result or {}).get('status') or 'unknown')]
        if media not in ('0', ''):
            bits.append(f"media={media}")
            bits.append(f"fetch={diag.get('media_bytes', 0)}b")
            bits.append(f"ocr={diag.get('ocr_chars', 0)}c")
        # Only when it happened, so the row stays short and its absence is
        # not a claim. This is the fact that separates "no date in it" from
        # "the date in it has passed".
        if (diag or {}).get('past_dropped'):
            bits.append(f"past={diag.get('past_dropped')}")
        db.log_sms(direction='inbound',
                   phone=(params.get('From') or ''),
                   body=(params.get('Body') or ''),
                   status=' '.join(bits)[:120])
    except Exception as e:                            # noqa: BLE001
        print(f"[sms-inbound] audit log failed (non-fatal): {e}")


def _process_inbound_sms(params: dict, db, *,
                         parser_factory=None,
                         fetch_media=None,
                         ocr=None,
                         send_sms=None,
                         log=None,
                         _diag=None) -> dict:
    """Process ONE inbound (already signature-verified) Twilio SMS.

    `params` is the Twilio form POST (From, Body, MessageSid, NumMedia,
    MediaUrl0, MediaContentType0, ...).

    Injectable seams keep this network-free in tests:
      parser_factory(user, db) -> object with .parse_emails([email]) -> dict
      fetch_media(url, content_type) -> (bytes, content_type) or None
      ocr(image_bytes, content_type) -> str | None
      send_sms(to, body, force=True) -> None
      log(str) -> None

    Never raises. Returns a compact result dict for the route to log / tests to
    assert.
    """
    log = log or (lambda m: print(f"[sms-inbound] {m}"))
    # A caller may pass no diag dict (tests, and the pre-2026-08-30 callers).
    # Everything below reads it, so give it a local one rather than guarding
    # each read.
    if _diag is None:
        _diag = {}
    if send_sms is None:
        send_sms = lambda to, body, force=True: sms_service.send_sms(
            to, body, db=db, force=force)
    result = {'status': None, 'user_id': None, 'events': 0, 'actions': 0,
              'replied': False, 'reply_body': None}

    params = params or {}
    from_phone = (params.get('From') or '').strip()
    body_text = (params.get('Body') or '').strip()
    message_sid = (params.get('MessageSid') or params.get('SmsSid') or '').strip()

    # ---- SENDER MATCHING (fail-closed, silent) -------------------------------
    # An unknown number, or a known number without consent, is dropped with NO
    # reply — never confirm existence to a stranger.
    user = None
    try:
        if from_phone:
            user = db.get_user_by_phone(from_phone)
    except Exception as e:
        log(f"sender lookup failed: {type(e).__name__}: {e}")
        user = None

    if (not user or not _user_active(user)
            or not (user.get('sms_opted_in_at'))):
        log(f"no opted-in user for sender {_obfuscate(from_phone)} — silent drop")
        result['status'] = 'no_match'
        return result

    # Opt-out ledger: a number that texted STOP is dropped silently too (STOP
    # itself is handled by Twilio Advanced Opt-Out + our own ledger elsewhere).
    try:
        if db.is_phone_opted_out(from_phone):
            log(f"sender {_obfuscate(from_phone)} is opted out — silent drop")
            result['status'] = 'opted_out'
            return result
    except Exception:
        # Fail-closed: if we can't confirm consent, drop silently.
        result['status'] = 'opted_out'
        return result

    result['user_id'] = user.get('id')
    # Beta gate (open beta returns True; a closed-beta rollback re-scopes here).
    if not sms_moments.user_in_pilot(user.get('email')):
        log(f"user {_obfuscate(from_phone)} not in SMS pilot — silent drop")
        result['status'] = 'not_in_pilot'
        return result

    owner_uid = _resolve_state_owner(db, user)

    # ---- IDEMPOTENCY (MessageSid dedupe) -------------------------------------
    # A Twilio retry of the same inbound must be a no-op. Marker mirrors
    # forward_in's fwd- scheme; also feeds the daily cap count.
    sms_id = SMS_PREFIX + (message_sid or 'nomsgid')
    try:
        if message_sid and db.is_email_processed(sms_id, owner_uid):
            log(f"duplicate MessageSid — no-op")
            result['status'] = 'duplicate'
            return result
    except Exception:
        pass

    # ---- PLAIN 'YES' commits the held payload --------------------------------
    if _is_yes(body_text):
        return _handle_yes(db, user, owner_uid, message_sid, sms_id,
                           send_sms, log, result)

    # ---- UNDO reverses the last batch ----------------------------------------
    # The escape hatch that makes "add everything" safe instead of
    # presumptuous (founder 2026-07-28). One word, no list to parse,
    # scoped to the most recent inbound message. Recoverable hide, not a
    # delete.
    if _is_undo(body_text):
        _src = _latest_sms_source(db, owner_uid)
        _n = db.undo_sms_source(owner_uid, _src) if _src else 0
        if _n:
            _reply(send_sms, user,
                   f"Done, removed {_n} thing{'' if _n == 1 else 's'} "
                   f"from your digest.", log, result)
            result['status'] = 'undone'
        else:
            _reply(send_sms, user,
                   "Nothing to undo right now.", log, result)
            result['status'] = 'undo_nothing'
        _mark_processed(db, owner_uid, sms_id, 'Undo', user.get('phone'))
        return result

    # ---- OPT-OUT comes first; nothing may reinterpret it ---------------------
    if _is_carrier_stop(body_text):
        # Twilio already blocked the number and sent its own confirmation.
        # Mirror it into OUR records so the nightly tick stops trying, and
        # stay silent rather than double-texting.
        try:
            db.add_sms_optout(from_phone, owner_uid)
            db.clear_user_sms_optin(user['id'])
        except Exception as e:                        # noqa: BLE001
            log(f"opt-out mirror failed: {type(e).__name__}: {e}")
        _mark_processed(db, owner_uid, sms_id, 'Opt-out', from_phone)
        result['status'] = 'opted_out_carrier_keyword'
        return result

    if _is_carrier_help(body_text):
        # Twilio answers HELP itself. Silence here prevents a double reply.
        _mark_processed(db, owner_uid, sms_id, 'Carrier keyword', from_phone)
        result['status'] = 'carrier_keyword'
        return result

    if _asks_to_stop(body_text):
        # Plain English, which Twilio does NOT intercept. Honor it in our
        # records and confirm in words, since no carrier message is coming.
        try:
            db.add_sms_optout(from_phone, owner_uid)
            db.clear_user_sms_optin(user['id'])
        except Exception as e:                        # noqa: BLE001
            log(f"opt-out failed: {type(e).__name__}: {e}")
        _reply(send_sms, user, REPLY_OPTED_OUT, log, result)
        _mark_processed(db, owner_uid, sms_id, 'Opt-out', from_phone)
        result['status'] = 'opted_out_intent'
        return result

    # ---- A DAY QUERY is answered from her stored items -----------------------
    # "What's happening tomorrow?" — the thing she reached for twice before
    # it existed. Answered before the parser ever runs, from the digest
    # state, so there is no extraction risk and no invented dates. Media
    # excluded: a photo is content, even if captioned like a question.
    _day = _asks_about_day(body_text)
    if _day and not (params.get('NumMedia') or '0').strip('0 '):
        _reply(send_sms, user,
               _answer_day_query(db, user, _day, user.get('timezone')),
               log, result)
        _mark_processed(db, owner_uid, sms_id, 'Day query', user.get('phone'))
        result['status'] = f'answered_{_day}'
        return result

    # ---- A COMPLAINT is a product report, not content to parse ---------------
    if (_looks_frustrated(body_text)
            and not (params.get('NumMedia') or '0').strip('0 ')):
        _reply(send_sms, user, REPLY_FRUSTRATION, log, result)
        _alert_founder_frustration(user, body_text, log)
        _mark_processed(db, owner_uid, sms_id, 'Feedback', user.get('phone'))
        result['status'] = 'frustration_ack'
        return result

    # ---- Tapbacks and emoji-only messages get silence ------------------------
    # An iPhone "Liked" on an SMS thread arrives as real text; it is a
    # reaction to OUR message, never content of her own.
    if (_is_reaction_or_noise(body_text)
            and not (params.get('NumMedia') or '0').strip('0 ')):
        _mark_processed(db, owner_uid, sms_id, 'Reaction', user.get('phone'))
        result['status'] = 'reaction_ignored'
        return result

    # ---- "hi" / "who is this?" gets oriented, not an apology -----------------
    if (_needs_orientation(body_text)
            and not (params.get('NumMedia') or '0').strip('0 ')):
        _reply(send_sms, user, REPLY_ORIENT, log, result)
        _mark_processed(db, owner_uid, sms_id, 'Orientation',
                        user.get('phone'))
        result['status'] = 'oriented'
        return result

    # ---- A bare courtesy closer gets silence, not a failed-parse apology -----
    # ("Thanks." / "Ok!" / "Got it") — only when there's no photo, since a
    # photo is always fresh content even if captioned "thanks".
    if (_is_conversational_closer(body_text)
            and not (params.get('NumMedia') or '0').strip('0 ')):
        _mark_processed(db, owner_uid, sms_id, 'Closer', user.get('phone'))
        result['status'] = 'closer_acknowledged'
        return result

    # ---- "Neither" / "it's for me" answers the kid question ------------------
    # The item is ALREADY committed (the question is appended after the
    # commit, never blocking), so this only confirms we're leaving it
    # unattributed. Requires something recent to be about, so the word
    # can't hijack an unrelated message.
    if (_is_not_a_kid_answer(body_text)
            and not (params.get('NumMedia') or '0').strip('0 ')
            and _latest_sms_source(db, owner_uid)):
        _reply(send_sms, user, "Got it, no kid on that one.", log, result)
        _mark_processed(db, owner_uid, sms_id, 'Kid reply', user.get('phone'))
        result['status'] = 'kid_declined'
        return result

    # ---- A BARE KID NAME answers "Which kid?" --------------------------------
    # The items are already committed, so this only refines attribution
    # (founder 2026-07-28). Scoped to the most recent SMS-sourced rows, and
    # only when the word IS one of her kids' names — anything else falls
    # through as a fresh message.
    _kid_reply = _match_kid_reply(body_text, _kid_names(db, owner_uid))
    if _kid_reply and not (params.get('NumMedia') or '0').strip('0 '):
        _last_src = _latest_sms_source(db, owner_uid)
        if _last_src:
            # Resolution order for a bare kid-name answer (red-team
            # 2026-08-03, two findings):
            #   1. Fill kid-less rows on her LATEST message (the common
            #      case: she's answering the question we just asked).
            #   2. Else fill kid-less rows on the most recent OTHER SMS
            #      message that still has any -- she texted flyer B before
            #      answering the question about flyer A; the answer belongs
            #      to the one still missing a kid, not blindly the newest.
            #   3. Else (nothing kid-less anywhere) treat it as a
            #      CORRECTION of the latest message's attribution and
            #      overwrite, scoped to that one message ("Soccer" guessed
            #      as Jack; she texts "Lucie" -- the old behavior
            #      apologized and kept the wrong kid).
            _corrected = False
            _n = db.attribute_sms_items_to_kid(owner_uid, _last_src,
                                               _kid_reply)
            if not _n:
                _other_src, _ = _other_kidless_sms_source(db, owner_uid,
                                                          _last_src)
                if _other_src:
                    _n = db.attribute_sms_items_to_kid(owner_uid, _other_src,
                                                       _kid_reply)
            if not _n:
                _n = db.attribute_sms_items_to_kid(owner_uid, _last_src,
                                                   _kid_reply,
                                                   overwrite=True)
                _corrected = bool(_n)
            if _n:
                _kid_said = ' and '.join(_kid_reply.split(','))
                _msg = (f"Got it, changed that to {_kid_said}."
                        if _corrected else f"Got it, that's {_kid_said}.")
                # Anything ELSE still missing a kid? Ask instead of letting
                # her think one answer covered every open question.
                _, _still_title = _other_kidless_sms_source(db, owner_uid,
                                                            None)
                if _still_title:
                    _msg += (f" Also, which kid for: "
                             f"{_fit_title(_still_title, 40)}?")
                _reply(send_sms, user, _msg, log, result)
                _mark_processed(db, owner_uid, sms_id, 'Kid reply',
                                user.get('phone'))
                result['status'] = ('kid_corrected' if _corrected
                                    else 'kid_attributed')
                return result

    # ---- A DATE-SHAPED REPLY answers our date question -----------------------
    # Only when something is actually parked AND the message carries no media
    # (a photo is always fresh content, never an answer). Anything that isn't
    # date-shaped falls through and is treated as a new message.
    if not (params.get('NumMedia') or '0').strip('0 '):
        _pending = None
        try:
            _pending = db.get_newest_pending_confirm(user['id'])
        except Exception:
            _pending = None
        if _pending:
            _iso = _parse_date_reply(body_text, user.get('timezone'))
            if _iso:
                return _handle_date_reply(db, user, owner_uid, _pending, _iso,
                                          sms_id, send_sms, log, result)

    # ---- RATE LIMIT (principal gate 2026-07-19: BEFORE media/OCR — the
    # runaway guard must guard the most expensive step) -----------------------
    used = _texts_today(db, owner_uid)
    if used >= MAX_TEXTS_PER_DAY:
        log(f"user {owner_uid} hit daily SMS cap ({used}) — processing nothing")
        _reply(send_sms, user, REPLY_RATE_LIMITED, log, result)
        result['status'] = 'rate_limited'
        return result

    # ---- EARLY IDEMPOTENCY MARK (principal gate 2026-07-19): Twilio's ~15s
    # webhook timeout retries while OCR/parse are still running; marking the
    # MessageSid processed BEFORE the slow work makes every retry a no-op.
    # _mark_processed is idempotent, so the later per-path marks are harmless.
    _mark_processed(db, owner_uid, sms_id, 'Text from you', from_phone)

    # ---- FREE-TEXT CORRECTION to the item(s) just texted in (Bug B) ----------
    # Founder incident 2026-08-02: "ignore tie dye day, it's just called X" is
    # not a bare kid name, date, or undo phrase, so without this it falls all
    # the way through to fresh parsing and mints a bogus NEW item from the
    # correction sentence itself. Default OFF pending bench-testing -- see
    # docs/handoffs/SMS_KID_ATTRIBUTION_AND_CORRECTION_PLAN_2026-08-02.md.
    # Scoped like the kid-reply/date-reply paths above: only the most recent
    # SMS-sourced item(s), only within a short freshness window, only when
    # short enough to plausibly be a one-line fix. "none" (or any classify
    # failure) falls through unchanged to today's behavior below -- this can
    # only ever ADD a correction, never block one that already worked.
    if (freetext_correction_enabled()
            and not (params.get('NumMedia') or '0').strip('0 ')
            and _looks_like_correction_candidate(body_text)):
        _corr_src, _corr_age = _latest_sms_source_with_age(db, owner_uid)
        if (_corr_src and _corr_age is not None
                and _corr_age <= CORRECTION_WINDOW_MINUTES):
            _corr_items = db.get_sms_source_items(owner_uid, _corr_src)
            if _corr_items:
                _verdict = _classify_correction(
                    _correction_client(), _correction_model(), _corr_items,
                    body_text, user_id=owner_uid)
                if (_verdict.get('action') == 'rename'
                        and _verdict.get('new_title')):
                    _n = db.rename_sms_source_title(
                        owner_uid, _corr_src, _verdict['new_title'])
                    if _n:
                        _reply(send_sms, user,
                               f"Got it, updated to: {_verdict['new_title']}.",
                               log, result)
                        _mark_processed(db, owner_uid, sms_id, 'Correction',
                                        user.get('phone'))
                        result['status'] = 'corrected_rename'
                        return result
                elif _verdict.get('action') == 'remove':
                    _n = db.undo_sms_source(owner_uid, _corr_src,
                                            reason='user_correction')
                    if _n:
                        _reply(send_sms, user, "Got it, removed.", log,
                               result)
                        _mark_processed(db, owner_uid, sms_id, 'Correction',
                                        user.get('phone'))
                        result['status'] = 'corrected_remove'
                        return result

    # ---- MEDIA ---------------------------------------------------------------
    try:
        num_media = int((params.get('NumMedia') or '0').strip() or '0')
    except (TypeError, ValueError):
        num_media = 0

    ocr_text = None
    if num_media > MAX_MEDIA:
        # Politely say we read only one; process the caption text if any, but
        # do NOT touch the extra attachments.
        _reply(send_sms, user, REPLY_TOO_MANY_MEDIA, log, result)
        _mark_processed(db, owner_uid, sms_id, 'Text from you', from_phone)
        result['status'] = 'too_many_media'
        return result

    if num_media == 1:
        media_ctype = (params.get('MediaContentType0') or '').split(';')[0].strip().lower()
        if media_ctype.startswith(AUDIO_CONTENT_PREFIX):
            _reply(send_sms, user, REPLY_AUDIO, log, result)
            _mark_processed(db, owner_uid, sms_id, 'Text from you', from_phone)
            result['status'] = 'audio_unsupported'
            return result
        media_url = (params.get('MediaUrl0') or '').strip()
        ocr_text = _ocr_media(media_url, media_ctype, fetch_media, ocr, log,
                              _diag)

    # Nothing to work with (no caption, no OCR text): say so honestly —
    # never ask "want me to add this?" with empty hands (founder pilot bug
    # 2026-07-19: her YES dead-ended at "nothing waiting").
    combined_text = '\n\n'.join(t for t in (body_text, ocr_text) if t).strip()
    # She sent a photo and the vision step gave us nothing back. That is a
    # READ failure, not an empty flyer, and it must not be reported as
    # "no date in that one" (2026-08-30 vendor outage: every OCR raised,
    # and every photo came back as if it were blank).
    photo_unreadable = bool(num_media == 1 and not (ocr_text or '').strip())
    if not combined_text:
        _reply(send_sms, user,
               REPLY_PHOTO_UNREADABLE if photo_unreadable
               else REPLY_NOTHING_FOUND, log, result)
        _mark_processed(db, owner_uid, sms_id, 'Text from you', from_phone)
        result['status'] = 'nothing_found'
        return result

    # ---- PARSE ---------------------------------------------------------------
    # Synthetic email dict, same shape forward_in builds (subject 'Text from
    # you', body = caption + OCR text, id = sms-<MessageSid> marker).
    email_for_parser = {
        'id': sms_id,
        'gmail_id': sms_id,
        'subject': 'Text from you',
        'body': combined_text,
        'sender': from_phone,
        'source_sender': from_phone,
    }

    received_iso = _received_iso(user)
    try:
        parsed = _parse_only(db, user, email_for_parser, parser_factory,
                             _diag) or {}
        # Collapse the parser's cross-bucket restatements BEFORE anything
        # counts, names, or commits them (2026-07-27: a 2-line note read as
        # "4 things ... plus 1 more").
        _dropped = _collapse_cross_bucket_dupes(parsed)
        if _dropped and log:
            log(f"collapsed {_dropped} cross-bucket duplicate item(s)")
        # One kid in the household: 'which kid' has an obvious answer.
        _filled = _autofill_single_kid(db, owner_uid, parsed)
        if _filled and log:
            log(f"auto-attributed {_filled} item(s) to the only kid")
    except Exception as e:
        # Fail-open: nothing was parked, so an ask would dead-end at YES.
        # Say we couldn't read it and invite a retry instead.
        log(f"parse error (fail-open): {type(e).__name__}: {e}")
        _reply(send_sms, user,
               REPLY_PHOTO_UNREADABLE if photo_unreadable
               else REPLY_NOTHING_FOUND, log, result)
        _mark_processed(db, owner_uid, sms_id, 'Text from you', from_phone)
        result['status'] = 'nothing_found'
        return result

    # ---- CONFIDENCE GATE -----------------------------------------------------
    # ---- PER-ITEM CONFIDENCE GATE (principal gate 2026-07-19) ---------------
    # A question-shaped caption holds EVERYTHING; otherwise items split
    # individually: grounded dates commit, everything else parks for YES. A
    # single grounded date never sweeps ungrounded siblings into the commit.
    if _looks_like_question(body_text) and not ocr_text:
        # "What are the 2 more?" is a question about OUR OWN last message,
        # answerable from the parked payload with no model call. Deflecting
        # it with "I can't answer questions yet" was absurd (founder,
        # 2026-07-27). Handle that one class here; everything else still
        # gets the honest coming-soon.
        if _asks_whats_waiting(body_text):
            _pending_row = None
            try:
                _pending_row = db.get_newest_pending_confirm(user['id'])
            except Exception:
                _pending_row = None
            if _pending_row:
                try:
                    _p = json.loads(_pending_row.get('payload')
                                    or '{}').get('parsed') or {}
                except Exception:
                    _p = {}
                _listing = _name_all(_p, user.get('timezone'))
                if _listing:
                    _reply(send_sms, user,
                           f"Waiting: {_listing}. Reply YES to add "
                           f"{'them' if _count_items(_p) > 1 else 'it'}.",
                           log, result)
                    result['status'] = 'listed_pending'
                    return result
            _reply(send_sms, user, REPLY_YES_NOTHING, log, result)
            result['status'] = 'listed_pending_empty'
            return result
        # A plain-text QUESTION with no photo isn't an item at all — answer
        # honestly instead of the confirm-ask (founder plan-ahead review
        # 2026-07-19). A question CAPTION on a photo still holds the photo's
        # items below.
        _reply(send_sms, user, REPLY_QUESTION, log, result)
        result['status'] = 'question_deferred'
        return result
    if _looks_like_question(body_text):
        grounded, held = ({'events': [], 'action_items': [],
                           'schedule_changes': []}, parsed)
    else:
        grounded, held = _split_grounded(parsed, combined_text, received_iso)
        # SHE TYPED IT AND SHE NAMED A DAY -> just do it, no confirm question
        # (founder call 2026-07-25: "of course I want it in my digest").
        # "Remind me to do X on Wednesday" is not ambiguous; asking
        # "Want this in your Digest? Reply YES" is pure friction. The date
        # comes from HER OWN WORDS, so this never invents one — it resolves
        # what she wrote. Scoped to typed text (no photo: OCR'd content is
        # someone else's words and still gets the confirm) and to
        # non-questions (those route above).
        # Strictly scoped: EXACTLY ONE held item and it carries NO date of
        # its own. An item with a parser-supplied but ungrounded date keeps
        # holding — that date may be invented, and her "Wednesday" is not
        # evidence for it. Multi-item messages keep holding too: one day
        # named in the text does not belong to every item in it.
        # ...and nothing else in the message already claimed a date: in
        # "Back to School Night is August 14. Also buy a red folder", the
        # 14th belongs to the event, not the folder.
        if (not ocr_text and not _any_items(grounded)
                and _single_dateless_item(held)):
            _typed_iso = _resolve_date_phrase(body_text, user.get('timezone'))
            if _typed_iso:
                grounded = _merge_parsed(
                    grounded, _apply_date_to_parsed(held, _typed_iso))
                held = {'events': [], 'action_items': [],
                        'schedule_changes': [], 'items_to_bring': []}

    # SHADOW (DATE_RESOLVER_SHADOW + 5-friendly allowlist, default OFF): after the
    # incumbent per-item grounding gate decides commit-vs-hold, run the C5
    # resolver on the SAME items and LOG disagreements only. NEVER alters the
    # grounded/held split above. Anchor = the SMS receipt day (a texted flyer is
    # contemporaneous). Fully fail-open — the whole block is wrapped.
    try:
        import date_resolver as _dr
        import date_provenance as _dp
        _uemail = (user.get('email') if isinstance(user, dict) else '') or ''
        if _dr.shadow_enabled() and _dp.user_in_date_allowlist(_uemail):
            for _key, _datef in (('events', 'date'),
                                 ('action_items', 'deadline'),
                                 ('schedule_changes', 'date')):
                for _item in (parsed.get(_key) or []):
                    if not isinstance(_item, dict):
                        continue
                    _inc = ('KEPT' if _grounded(_item.get(_datef), received_iso,
                                                combined_text) else 'STRIPPED')
                    _dr.run_shadow(_uemail, [_item], combined_text, received_iso,
                                   [_inc], context='sms',
                                   tz=(user.get('timezone') if isinstance(user, dict)
                                       else None))
    except Exception as _e:
        log(f"date-resolver-shadow skipped (non-fatal): {type(_e).__name__}: {_e}")

    has_grounded = bool(grounded.get('events') or grounded.get('action_items')
                        or grounded.get('schedule_changes')
                        or grounded.get('items_to_bring'))
    has_held = bool(held.get('events') or held.get('action_items')
                    or held.get('schedule_changes')
                    or held.get('items_to_bring'))

    # PHOTO content with no kid signal: be honest that it looks off-domain
    # and hand her the override (founder copy 2026-07-26). Nothing commits
    # yet — the WHOLE payload parks; an affirmation (or a date, when it
    # also lacks one) commits it. Typed text never hits this branch.
    if (ocr_text and (has_grounded or has_held)
            and not _looks_kid_related(db, owner_uid, parsed,
                                       combined_text)):
        payload = json.dumps({'email': email_for_parser, 'parsed': parsed},
                             separators=(',', ':'))
        db.add_sms_pending_confirm(message_sid or sms_id, user['id'],
                                   owner_uid, payload)
        ask = (REPLY_NOT_KID if has_grounded else REPLY_NOT_KID_DATELESS)
        _reply(send_sms, user, ask, log, result)
        result['status'] = 'not_kid_asked'
        return result

    if has_held:
        # The source's own weekday words become per-item dates BEFORE the
        # payload parks, so a later YES commits every item with its OWN day
        # (founder test 2026-07-27: the bake-sale note named Monday AND
        # Tuesday; asking "what date?" was wrong, and a single answer would
        # have swept one date across both items).
        _resolve_item_weekdays(held, combined_text, user.get('timezone'))
        # Park the ungrounded remainder for a later YES (whole payload when
        # nothing was grounded).
        payload = json.dumps({'email': email_for_parser, 'parsed': held},
                             separators=(',', ':'))
        db.add_sms_pending_confirm(message_sid or sms_id, user['id'],
                                   owner_uid, payload)

    if not has_grounded:
        if has_held:
            # Ask about the DATE by name rather than a bare "reply YES" —
            # she's in a live thread and can just answer (founder call
            # 2026-07-25). When every parked item now carries its own date,
            # propose them ALL; otherwise a single suggestion becomes "Is
            # that Tue Jul 28?", and with nothing, an open "what date?".
            _titles = _pending_titles(held)
            _title = _titles[0] if _titles else 'that'
            _dated = _dated_items_listing(held, user.get('timezone'))
            if len(_dated) > 1 and _count_blank_dates(held) == 0:
                listing = ', '.join(
                    f"{_fit_title(t)} "
                    f"{_friendly_date(d, user.get('timezone'))}"
                    for t, d in _dated[:3])
                _reply(send_sms, user, REPLY_MULTI_GUESS.format(
                    n=len(_dated), listing=listing), log, result)
            else:
                _suggested = _suggested_date(held)
                if _suggested:
                    _reply(send_sms, user, REPLY_DATE_GUESS.format(
                        title=_title,
                        guess=_friendly_date(_suggested,
                                             user.get('timezone'))),
                        log, result)
                else:
                    _reply(send_sms, user,
                           REPLY_DATE_ASK.format(title=_title), log, result)
            result['status'] = 'confirm_asked'
        else:
            # Parse produced NOTHING (no items at all): never ask a YES
            # question with an empty tray (founder pilot bug 2026-07-19).
            # WHY it produced nothing decides which sentence is true
            # (2026-08-30). A caption rides with the photo, so combined_text
            # is non-empty and this is the branch her screenshot actually
            # landed in -- it must not blame the photo's contents when we
            # could not read the photo, and must not claim there was no date
            # when the parser found one and dropped it for being past.
            if photo_unreadable:
                _reply(send_sms, user, REPLY_PHOTO_UNREADABLE, log, result)
            elif _diag.get('past_dropped'):
                _reply(send_sms, user, REPLY_PAST_DATED, log, result)
                result['status'] = 'past_dated'
                return result
            else:
                _reply(send_sms, user, REPLY_NOTHING_FOUND, log, result)
            result['status'] = 'nothing_found'
        return result

    # ---- COMMIT (grounded items only) ----------------------------------------
    try:
        # Commit the ALREADY-parsed grounded items (via a canned parser) so
        # extraction ran exactly once — committed items are byte-identical to
        # what the gate inspected, so no date can drift on a re-parse.
        events, actions = ingest_synthetic_email(
            db, user, owner_uid, email_for_parser, sms_id,
            parser_factory=(lambda u, d: _CannedParser(grounded)),
            log=log)
    except Exception as e:
        log(f"ingest error (fail-open, asking): {type(e).__name__}: {e}")
        _reply(send_sms, user, REPLY_CONFIRM, log, result)
        result['status'] = 'confirm_asked'
        return result

    result['events'], result['actions'] = events, actions

    # DID ANY OF IT ACTUALLY LAND? ingest returns the EXISTING row when
    # dedup matches, so "events or actions" being truthy does NOT mean we
    # stored anything new — texting a flyer already in her digest replied
    # "Got it. Added: ..." for two items that were already there
    # (founder question 2026-07-30; the dedup itself is correct, the reply
    # was the lie). Ground truth: count rows carrying THIS message's
    # source id. Zero means everything was already known.
    _newly_stored = _count_stored_by_source(db, owner_uid, sms_id, log)

    if (events or actions) and _newly_stored == 0 and not has_held:
        # Nothing landed. Two honest explanations, and they need DIFFERENT
        # replies (red-team 2026-08-03): all-past-dated content got "Good
        # news, that one's already in your Digest" -- a flat lie; nothing
        # was stored and nothing was there before. Check the dates before
        # claiming she already has it.
        if _all_grounded_dates_past(grounded, user.get('timezone')):
            _reply(send_sms, user, REPLY_PAST_DATED, log, result)
            result['status'] = 'past_dated'
            return result
        # Everything she sent was already in her digest. Say so — that's
        # reassurance ("it's handled"), not an error.
        _reply(send_sms, user, REPLY_ALREADY, log, result)
        result['status'] = 'already_have_it'
        return result

    if events or actions:
        _tz = user.get('timezone')
        # Describe what LANDED, from the DB, not the pre-insert dict --
        # a deduped-away item must not be named or counted (red-team
        # 2026-08-03: "First up" named the one item that did NOT newly
        # land). Falls back to the parsed dict on any read error.
        _reply_basis = (_stored_parsed_for_source(db, owner_uid, sms_id)
                        or grounded)
        # PARTIAL DEDUP is a real state and must be said out loud
        # (founder 2026-08-03: re-texted a 4-item flyer, one item newly
        # stored, reply named ONLY it -- read as "we saw 1 of 4"). When
        # some of this message's items were already in the digest, say so.
        _some_deduped = (_newly_stored is not None and _newly_stored > 0
                         and _count_items(grounded) > _newly_stored)
        _rest_note = (" The rest is already in your digest."
                      if _some_deduped else "")
        if has_held:
            # NAME the waiting items too, with whatever date each resolved
            # to. The old copy ("Plus 2 more. Some items had no clear
            # date.") hid both what they were and whether their day had
            # been figured out — the founder had to ask "what are the 2
            # more?" and could not see that Monday never resolved
            # (2026-07-27).
            _held_listing = _name_all(held, _tz)
            _reply(send_sms, user,
                   f"{_added_reply(_reply_basis, _tz, n_override=_newly_stored)}"
                   f"{_rest_note} "
                   f"Also waiting: {_held_listing}. Reply YES to add "
                   f"{'those' if _count_items(held) > 1 else 'that'} too.",
                   log, result)
        else:
            # Re-send of an already-answered batch: if the deduped twins
            # all carry one kid answer from before, inherit it onto the
            # new row(s) instead of re-asking the question she already
            # answered (founder 2026-08-03).
            _kid_note, _question = '', _kid_question(db, owner_uid, grounded)
            if _some_deduped and _question:
                _inherited = _inherit_kid_from_prior_send(
                    db, owner_uid, sms_id, grounded)
                if _inherited:
                    db.attribute_sms_items_to_kid(owner_uid, sms_id,
                                                  _inherited)
                    _said = ' and '.join(_inherited.split(','))
                    _kid_note = f" Tagged {_said}, same as before."
                    _question = ''
            _reply(send_sms, user,
                   _added_reply(_reply_basis, _tz, n_override=_newly_stored)
                   + _rest_note + _kid_note + _question,
                   log, result)
        result['status'] = 'added'
    else:
        # Grounded date but nothing persisted: it already exists in the
        # digest (dedup) or is past-dated. Tell her WHICH, honestly --
        # never ask a dead-end YES, and never claim "already in your
        # digest" about a past date that was simply dropped.
        if _all_grounded_dates_past(grounded, user.get('timezone')):
            _reply(send_sms, user, REPLY_PAST_DATED, log, result)
            result['status'] = 'past_dated'
        else:
            _reply(send_sms, user, REPLY_ALREADY, log, result)
            result['status'] = 'already_have_it'
    return result


# ---------------------------------------------------------------------------
# YES handler
# ---------------------------------------------------------------------------

def _handle_date_reply(db, user, owner_uid, pending, iso_date, sms_id,
                       send_sms, log, result):
    """She answered our date question. Stamp the date onto the parked items
    that lacked one and commit through the SAME ingest path as YES."""
    try:
        held = json.loads(pending.get('payload') or '{}')
    except Exception:
        held = {}
    email_dict = held.get('email') or {}
    parsed = held.get('parsed') or {}
    # One replied date may fill ONE blank. With several blank items the
    # answer is ambiguous (whose date is it?) — never sweep it across all
    # of them (founder test 2026-07-27: a reply of "Monday" would have
    # landed on the brownies too). Multiple blanks: bounce the question
    # back naming both rather than guessing.
    if _count_blank_dates(parsed) > 1:
        titles = _pending_titles(parsed)
        _reply(send_sms, user,
               ("I have {n} things waiting ({titles}) and I'm not sure "
                "which one that date is for. Text it like 'cupcakes "
                "Monday' and I'll sort them out.").format(
                    n=len(titles),
                    titles=', '.join(_fit_title(t, 30) for t in titles[:3])),
               log, result)
        result['status'] = 'date_reply_ambiguous'
        return result
    parsed = _apply_date_to_parsed(parsed, iso_date)
    held_source = email_dict.get('id') or sms_id

    try:
        events, actions = ingest_synthetic_email(
            db, user, owner_uid, email_dict, held_source,
            parser_factory=(lambda u, d: _CannedParser(parsed)),
            log=log)
    except Exception as e:
        log(f"date-reply ingest error (fail-open): {type(e).__name__}: {e}")
        _reply(send_sms, user, REPLY_CONFIRM, log, result)
        result['status'] = 'date_reply_ingest_error'
        return result

    db.mark_pending_confirm_consumed(pending.get('id'))
    result['events'], result['actions'] = events, actions
    _mark_processed(db, owner_uid, sms_id, 'Date reply', user.get('phone'))

    if events or actions:
        titles = _pending_titles(parsed)
        _reply(send_sms, user,
               REPLY_DATE_APPLIED.format(
                   title=(titles[0] if titles else 'that'),
                   when=_friendly_date(iso_date, user.get('timezone'))),
               log, result)
        result['status'] = 'date_reply_added'
    else:
        _reply(send_sms, user, REPLY_ALREADY, log, result)
        result['status'] = 'date_reply_already'
    return result


def _fit_title(title: str, limit: int = 40) -> str:
    t = (title or '').strip()
    if len(t) <= limit:
        return t
    cut = t[:limit - 3]
    if ' ' in cut:
        cut = cut.rsplit(' ', 1)[0]
    return cut + '...'


def _friendly_date(iso_date: str, tz_name: str = None) -> str:
    """'2026-07-28' -> 'Tue Jul 28'. A parser date may carry a TIME
    ('2026-07-30 17:30' — the events schema is "YYYY-MM-DD or YYYY-MM-DD
    HH:MM if time specified"), and dropping it lost the whole point of a
    time-change message (founder 2026-07-27: "What about the time
    change?"). Renders as 'Thu Jul 30, 5:30pm'."""
    raw = (iso_date or '').strip()
    try:
        from datetime import datetime as _dt
        label = _dt.strptime(raw[:10], '%Y-%m-%d').strftime('%a %b %-d')
    except Exception:
        return raw
    t = _friendly_time(raw[10:])
    return f"{label}, {t}" if t else label


def _friendly_time(fragment: str) -> str:
    """'17:30' -> '5:30pm'; '17:00' -> '5pm'. Empty for anything unclear."""
    m = re.search(r'(\d{1,2}):(\d{2})', fragment or '')
    if not m:
        return ''
    hh, mm = int(m.group(1)), m.group(2)
    if not (0 <= hh <= 23):
        return ''
    suffix = 'am' if hh < 12 else 'pm'
    h12 = hh % 12 or 12
    return f"{h12}{'' if mm == '00' else ':' + mm}{suffix}"


# Trailing day/date phrases the parser leaves inside a title. We append the
# resolved date ourselves, so leaving them produces "moved to Thursday Thu
# Jul 30" (founder 2026-07-27: "Why is the date said twice?").
_TRAILING_WHEN_RE = re.compile(
    r'[\s,]*\b(?:on|to|for|this|next|starting|beginning)?\s*'
    r'(?:mon|tues|wednes|thurs|fri|satur|sun)day'
    r'(?:\s+(?:this|next)\s+week)?\s*$', re.IGNORECASE)
_TRAILING_RELATIVE_RE = re.compile(
    r'[\s,]*\b(?:tomorrow|today|tonight|this week|next week)\s*$',
    re.IGNORECASE)


# "moved from (its/the) usual day/time" is parser scaffolding. Left in, it
# strands the appended date on the FROM side: "moved from usual day Thu Jul
# 30, 5:30pm" reads as if Thursday were the OLD day (founder 2026-07-27).
_FROM_USUAL_RE = re.compile(
    r'\s*\bfrom\s+(?:its|the|their)?\s*usual\s+(?:day|time|schedule)\b',
    re.IGNORECASE)


def _strip_trailing_when(title: str):
    """Prepare a title for an appended date. Returns (title, connector).

    The connector is 'to' when the title ended with "... to <weekday>", so
    the caller can re-attach the resolved date on the correct side:
    "Soccer practice moved TO Thu Jul 30" rather than the ambiguous
    "Soccer practice moved from usual day Thu Jul 30" (founder
    2026-07-27: "it sounds like July 30, 5:30 is the usual day")."""
    t = (title or '').strip()
    connector = ''
    for _ in range(2):        # e.g. "... to Thursday this week"
        m = _TRAILING_WHEN_RE.search(t)
        if m and re.match(r'^[\s,]*to\b', m.group(0), re.IGNORECASE):
            connector = 'to'
        new = _TRAILING_RELATIVE_RE.sub('', _TRAILING_WHEN_RE.sub('', t))
        new = new.rstrip(' ,;-').strip()
        if new == t or not new:
            break
        t = new
    # Drop the now-dangling "from usual day" scaffolding.
    cleaned = _FROM_USUAL_RE.sub('', t).rstrip(' ,;-').strip()
    if cleaned:
        t = cleaned
    return (t or (title or '').strip()), connector


def _handle_yes(db, user, owner_uid, message_sid, sms_id, send_sms, log, result):
    """A bare YES: commit EVERY un-consumed pending payload for this user
    via the SAME ingest path. Dates are committed verbatim — never
    re-inferred or upgraded. Nothing pending gets a graceful nudge.

    Every, not just the newest (red-team 2026-08-03): two dateless
    reminders in a row each parked their own confirm hold; one "yes"
    consumed only the second, silently stranding the first while she
    reasonably believed both landed. We asked the question twice, so one
    yes answers both. Capped at a small fixed number of holds per YES so a
    pathological backlog can't run away; each hold is consumed as it
    commits, so a retry never double-adds."""
    MAX_HOLDS_PER_YES = 5
    total_events = total_actions = 0
    merged_parsed = None
    merged_stored = 0
    consumed_any = False
    ingest_errored = False
    for _ in range(MAX_HOLDS_PER_YES):
        pending = None
        try:
            pending = db.get_newest_pending_confirm(user['id'])
        except Exception as e:
            log(f"pending lookup failed: {type(e).__name__}: {e}")
            pending = None
        if not pending:
            break

        try:
            held = json.loads(pending.get('payload') or '{}')
        except Exception:
            held = {}
        email_dict = held.get('email') or {}
        parsed = held.get('parsed') or {}
        held_source = email_dict.get('id') or sms_id

        try:
            events, actions = ingest_synthetic_email(
                db, user, owner_uid, email_dict, held_source,
                parser_factory=(lambda u, d, _p=parsed: _CannedParser(_p)),
                log=log)
        except Exception as e:
            log(f"YES ingest error (fail-open): {type(e).__name__}: {e}")
            ingest_errored = True
            break

        if not (events or actions):
            # Nothing from this hold could commit (a dateless EVENT can't
            # clear the grounding gate). Consuming anyway would silently
            # burn the item forever, with the reply claiming "nothing
            # waiting" (QA finding 2026-08-03). Leave the hold intact so
            # her date reply can still rescue it, and re-ask for the date.
            _titles = _pending_titles(parsed)
            if _titles and not consumed_any:
                _reply(send_sms, user,
                       (f"I still need a date for {_fit_title(_titles[0], 40)} "
                        f"before I can add it. Text me the date."),
                       log, result)
                _mark_processed(db, owner_uid, sms_id, 'YES',
                                user.get('phone'))
                result['status'] = 'yes_needs_date'
                return result
            break

        db.mark_pending_confirm_consumed(pending.get('id'))
        consumed_any = True
        total_events += events
        total_actions += actions
        stored = _count_stored_by_source(db, owner_uid, held_source, log)
        if stored:
            merged_stored += stored
        merged_parsed = (parsed if merged_parsed is None
                         else _merge_parsed(merged_parsed, parsed))

    if ingest_errored and not consumed_any:
        _reply(send_sms, user, REPLY_CONFIRM, log, result)
        result['status'] = 'yes_ingest_error'
        return result
    if not consumed_any:
        _reply(send_sms, user, REPLY_YES_NOTHING, log, result)
        result['status'] = 'yes_nothing_pending'
        return result

    result['events'], result['actions'] = total_events, total_actions
    # Mark THIS YES message processed for idempotency.
    _mark_processed(db, owner_uid, sms_id, 'YES', user.get('phone'))

    if total_events or total_actions:
        _reply(send_sms, user,
              _added_reply(merged_parsed or {},
                           n_override=(merged_stored or None)), log, result)
        result['status'] = 'yes_added'
    else:
        _reply(send_sms, user, REPLY_YES_NOTHING, log, result)
        result['status'] = 'yes_nothing_added'
    return result


# ---------------------------------------------------------------------------
# Media fetch (real path; tests inject fetch_media)
# ---------------------------------------------------------------------------

def _ocr_media(media_url, media_ctype, fetch_media, ocr, log, _diag=None):
    """Download the one media attachment and OCR it. Returns extracted text or
    None. All failures return None (the caller falls back to the confirm ask).
    fetch_media + ocr are injectable seams so tests never hit the network."""
    if not media_url:
        return None
    try:
        fetched = (fetch_media or _default_fetch_media)(media_url, media_ctype)
    except Exception as e:
        log(f"media fetch failed: {type(e).__name__}: {e}")
        return None
    if not fetched:
        return None
    image_bytes, ctype = fetched
    if _diag is not None:
        _diag['media_bytes'] = len(image_bytes or b'')
    if not image_bytes:
        return None
    try:
        _text = (ocr or _default_ocr)(image_bytes, ctype or media_ctype)
        if _diag is not None:
            _diag['ocr_chars'] = len(_text or '')
        return _text
    except Exception as e:
        log(f"OCR failed: {type(e).__name__}: {e}")
        return None


def _default_fetch_media(media_url, media_ctype):
    """Fetch a Twilio MediaUrl0 with HTTP basic auth (account SID/token), follow
    the 302 to S3, enforce the content-type allowlist + 5MB cap (Content-Length
    pre-check AND streamed re-check). Returns (bytes, content_type) or None.
    Only reached on the real path — tests inject fetch_media.

    Host allowlist (principal gate 2026-07-19, defense-in-depth): we only ever
    GET api.twilio.com with our account credentials. MediaUrl0 is covered by
    the webhook HMAC and requests strips auth on cross-host redirects, but the
    host check removes the SSRF/credential-exfil class outright even if
    signature validation were ever weakened."""
    import requests
    import sms_media
    from urllib.parse import urlparse
    try:
        p = urlparse(media_url)
        host = (p.hostname or '').lower()
        # Twilio serves MMS media from BOTH api.twilio.com and its Media
        # Content Service hosts (mcs.us1.twilio.com and regional siblings).
        # The original check allowed only api.twilio.com, so every mcs-hosted
        # photo was rejected before download: fetch None -> no OCR text -> a
        # captionless photo fell straight to "Hmm, I couldn't find a date or
        # to-do in that one." That was the founder's repeated screenshot
        # failure (2026-07-19 through 2026-07-26) while typed texts worked.
        # Still tight: https only, and the host must BE twilio.com or sit
        # under it (endswith('.twilio.com') rejects evil-twilio.com and
        # twilio.com.evil.net), so the SSRF/credential-exfil guard holds.
        if p.scheme != 'https' or not (
                host == 'twilio.com' or host.endswith('.twilio.com')):
            return None
    except Exception:
        return None
    sid = os.environ.get('TWILIO_ACCOUNT_SID')
    token = os.environ.get('TWILIO_AUTH_TOKEN')
    if not sid or not token:
        return None
    try:
        with requests.get(media_url, auth=(sid, token), stream=True,
                          timeout=30, allow_redirects=True) as resp:
            if resp.status_code != 200:
                return None
            ctype = (resp.headers.get('Content-Type') or media_ctype or '')
            ctype = ctype.split(';')[0].strip().lower()
            if ctype not in sms_media.SUPPORTED_IMAGE_TYPES:
                return None
            # Pre-check declared size.
            clen = resp.headers.get('Content-Length')
            if clen and clen.isdigit() and int(clen) > MAX_MEDIA_BYTES:
                return None
            chunks = []
            total = 0
            for chunk in resp.iter_content(chunk_size=64 * 1024):
                if not chunk:
                    continue
                total += len(chunk)
                if total > MAX_MEDIA_BYTES:
                    return None   # streamed re-check: over cap, bail
                chunks.append(chunk)
            return b''.join(chunks), ctype
    except Exception:
        return None


def _default_ocr(image_bytes, content_type):
    import sms_media
    return sms_media.ocr_image(image_bytes, content_type)


# ---------------------------------------------------------------------------
# Parser plumbing
# ---------------------------------------------------------------------------

class _CannedParser:
    """Wraps an already-parsed dict so ingest_synthetic_email can persist it
    without re-calling Claude. Used to commit exactly what the confidence gate
    (or the held YES payload) saw — no second extraction, no date drift."""

    def __init__(self, parsed):
        self._parsed = parsed or {}

    def parse_emails(self, emails):
        return self._parsed


def _parse_only(db, user, email_for_parser, parser_factory, _diag=None):
    """Run extraction ONCE to inspect confidence, without persisting. On the
    real path uses the same Digest 2.0 extractor as forward-in; tests inject
    parser_factory.

    `_diag` collects the out-of-band facts a zero-item parse needs to be
    reported honestly. Today that is `past_dropped`: the parser filters
    already-passed dates internally, so an all-past flyer arrives here
    indistinguishable from a flyer with no dates at all, and the SMS reply
    picked the wrong one of those two sentences (2026-08-30).
    """
    if parser_factory is not None:
        parser = parser_factory(user, db)
        parsed = parser.parse_emails([email_for_parser]) or {}
        past_dropped = getattr(parser, '_last_past_dropped', 0)
    else:
        from submitted_extract import parse_submitted_email
        parsed, diagnostics = parse_submitted_email(
            db, user, email_for_parser)
        past_dropped = diagnostics.get('past_dropped', 0)
    if _diag is not None:
        try:
            _diag['past_dropped'] = int(past_dropped or 0)
        except (TypeError, ValueError):
            _diag['past_dropped'] = 0
    _debug_capture(db, user, email_for_parser, parsed)
    return parsed


def _debug_capture(db, user, email_for_parser, parsed):
    """FOUNDER-ONLY diagnostic trail: persist exactly what the parser was
    given (the caption + OCR text) and exactly what it returned, so a
    zero-item parse is a readable fact instead of a guessing round (the
    2026-07-19..26 saga took four rounds because every intermediate was
    invisible). Scoped hard to the founder's own account — this stores HER
    OWN message content for her own debugging, never JP's or Becky's.
    Keeps the newest 20 rows. Never raises."""
    try:
        if (user.get('email') or '').lower() != 'alixgrosbard@gmail.com':
            return
        payload = json.dumps({
            'body': (email_for_parser.get('body') or '')[:4000],
            'parsed': parsed,
        }, separators=(',', ':'))[:8000]
        with db._connection() as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS sms_debug_capture ("
                f"id {db_portable.autoincrement_pk(conn)}, "
                "created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, "
                "payload TEXT)")
            conn.execute(
                "INSERT INTO sms_debug_capture (payload) VALUES (?)",
                (payload,))
            conn.execute(
                "DELETE FROM sms_debug_capture WHERE id NOT IN "
                "(SELECT id FROM sms_debug_capture ORDER BY id DESC LIMIT 20)")
    except Exception as e:                            # noqa: BLE001
        print(f"[sms-inbound] debug capture failed (non-fatal): {e}")


def _received_iso(user):
    """Today's date in the user's tz, as the 'email date' anchor for the
    date_provenance proximity check (an SMS has no envelope date)."""
    try:
        from time_utils import today_iso
        return today_iso(user.get('timezone') or 'America/New_York')
    except Exception:
        return ''
