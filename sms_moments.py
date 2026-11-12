"""
Right-moment SMS — Phase 1 of the SMS product (docs/handoffs/SMS_PRD.md).

ONE text per user per local day, in the 20:00-20:29 user-local window
(texts land 8:00-8:15 in practice), only
when tomorrow has a prep-style item the parent has ALREADY SEEN in a sent
digest. On nights with nothing to prep: silence. Founder-only pilot.

Safety stack (every layer independent, all must pass to send):
  - SMS_ENABLED (master flag, sms_service) AND SMS_MOMENTS_ENABLED (this
    feature's flag) — both default OFF, both read at call time.
  - SMS_PILOT_ALLOWLIST membership (founder only).
  - users.phone + users.sms_opted_in_at present.
  - users.timezone VALIDATES against pytz. A bad/missing tz means SKIP,
    never a fallback guess (red-team: the quiet-hours helper fails open
    toward "awake"; the window check must not inherit that).
  - Already-surfaced rule: items must predate the user's latest sent
    digest. A fresh extraction claim never goes out by text.
  - Idempotency claim in sms_moments BEFORE send (the one-per-day cap).
  - Tick-level circuit breaker: more than TICK_MAX_SENDS eligible users in
    one tick means a gate broke — abort the whole tick loudly.

This module is the ONLY code path that sends moment texts. The digest
catch-up / rescue paths must never import it.
"""

import html as _html_mod
import json
import os
import re
import uuid
from datetime import datetime, timedelta

try:
    import pytz
except Exception:  # pragma: no cover - pytz is a hard dep elsewhere
    pytz = None

import sms_service


# DEAD-BUT-PARKED as of 2026-07-18 (open beta, founder order): the beta
# is now anyone who opts in via the settings card; membership IS the
# opt-in (phone + sms_opted_in_at). The frozenset is kept for one-flip
# rollback per house pattern — to close the beta, restore the membership
# check in user_in_pilot below. Don't grow this list.
SMS_PILOT_ALLOWLIST = frozenset({
    'alixgrosbard@gmail.com',
    'jpkafenbaum@gmail.com',
    'beckykatzdavis@gmail.com',
})

PURPOSE = 'right_moment'
# Send window: texts land 20:00-20:15 in practice (first 15-min tick in
# the window sends; the tail is slack for a delayed tick, never a second
# send). Moved from 19:30 on 2026-07-14: the persona panel put the
# act-moment after bedtime, hands free at the backpack launchpad, and
# Alix set the target at 8:00-8:15.
WINDOW_START_MIN = 20 * 60          # 20:00 inclusive
WINDOW_END_MIN = 20 * 60 + 29       # 20:29 inclusive (slack, pre-quiet-hours)
# Circuit breaker: raised 5 -> 25 for the open beta (2026-07-18). The
# active base is ~50; more than 25 qualifying the same tick still smells
# like a gate failure and aborts the whole tick.
TICK_MAX_SENDS = 25
SMS_CHAR_LIMIT = 160
SIGNATURE = ' - DailyNest'
FIRST_TEXT_SUFFIX = ' Reply STOP to opt out.'


def sms_moments_enabled() -> bool:
    """Phase 1 feature flag. Default OFF, read at call time (house idiom),
    so the tick can stay dark while SMS_ENABLED is on for admin test sends."""
    return str(os.environ.get('SMS_MOMENTS_ENABLED', '')).strip().lower() in (
        '1', 'true', 'yes', 'on')


def user_in_pilot(email: str) -> bool:
    """Open beta (2026-07-18): any customer may opt in, so the pilot gate
    passes everyone — consent (phone + sms_opted_in_at) is the real gate,
    enforced by evaluate_user and the tick's DB query. Rollback: replace
    the body with membership in SMS_PILOT_ALLOWLIST."""
    return True


# ---------------------------------------------------------------------------
# Qualifiers (pure functions; precision beats recall — when unsure, no text)
# ---------------------------------------------------------------------------

# GEAR/THEME: the event only works if something is laid out / packed tonight.
_GEAR_PATTERNS = re.compile(
    r'\b('
    r'spirit (day|week)|theme day|dress[- ](up|down)|dress as|'
    r'wear (your|a|red|blue|green|yellow|orange|purple|pink|white|black|'
    r'team|school|class)|'
    r'pajama|pyjama|crazy hair|silly sock|hat day|twin day|'
    r'team day|jersey|costume|'
    r'water day|splash day|swim ?suit|swim day|'
    r'bring (a|your|in)|pack (a|your)|'
    r'show[- ]and[- ]tell'
    r')\b', re.IGNORECASE)

# SCHEDULE SHIFT: tomorrow's pickup/dropoff differs from the normal day.
_SCHEDULE_SHIFT_PATTERNS = re.compile(
    r'\b('
    r'early (pickup|pick[- ]up|dismissal|release|out)|'
    r'half[- ]day|late start|delayed (start|opening)|'
    r'noon dismissal|early closing|closes? early'
    r')\b', re.IGNORECASE)

# FORM DUE: any live action item with tomorrow's deadline qualifies by type.
_FORM_ITEM_TYPES = {'action', 'permission_slip', 'rsvp', 'payment', 'form'}


def is_gear_theme(title: str) -> bool:
    return bool(_GEAR_PATTERNS.search(title or ''))


def is_schedule_shift(title: str) -> bool:
    return bool(_SCHEDULE_SHIFT_PATTERNS.search(title or ''))


def _ts_str(value) -> str:
    """A stored timestamp as 'YYYY-MM-DD HH:MM:SS' text ('' when empty).

    SQLite hands back the text it stored; Postgres hands back a datetime for
    a TIMESTAMP column, and `datetime < str` raises. Normalising both sides to
    SQLite's CURRENT_TIMESTAMP format keeps the string compare below exact on
    either engine. Timezone-aware values are taken as UTC wall clock (the
    columns are UTC)."""
    if value is None:
        return ''
    if hasattr(value, 'strftime'):
        try:
            if getattr(value, 'tzinfo', None) is not None:
                from datetime import timezone as _tz
                value = value.astimezone(_tz.utc).replace(tzinfo=None)
            return value.strftime('%Y-%m-%d %H:%M:%S')
        except (ValueError, OverflowError):
            return ''
    text = str(value).strip().replace('T', ' ')
    return text


def _surfaced(item: dict, last_digest_sent_at: str) -> bool:
    """Already-surfaced rule: the item must have existed before the user's
    latest sent digest (so she has already seen it on a page where an
    extraction error is cheap). String compare works — both timestamps are
    SQLite CURRENT_TIMESTAMP format. No sent digest = nothing is surfaced."""
    last_digest_sent_at = _ts_str(last_digest_sent_at)
    if not last_digest_sent_at:
        return False
    created = _ts_str(item.get('created_at'))
    return bool(created) and created < last_digest_sent_at


def _sms_kid(item) -> str:
    """Kid label for a text. A door-blank is unlabeled, even if a leftover
    child_name is still on the row."""
    try:
        from clue_attribution import door_kid_is_blank
        if door_kid_is_blank(item):
            return ''
    except Exception:
        pass
    if not isinstance(item, dict):
        return ''
    return item.get('child_name') or item.get('child') or ''


def qualify_items(events: list, actions: list,
                  last_digest_sent_at: str) -> list:
    """Filter tomorrow's raw items down to prep-style, already-surfaced ones.
    Returns dicts sorted by priority: form due (0) > gear (1) > shift (2)."""
    out = []
    for a in actions or []:
        if a.get('_briefing_linked_event_canceled'):
            continue
        if (a.get('item_type') or 'action') not in _FORM_ITEM_TYPES:
            continue
        if not _surfaced(a, last_digest_sent_at):
            continue
        if _is_fragment_task(a.get('task')):
            continue
        out.append({'kind': 'form_due', 'priority': 0,
                    'text': a.get('task') or '',
                    'kid': _sms_kid(a),
                    'key': a.get('item_id') or '',
                    'source': a.get('source_email_id') or '',
                    'thread': a.get('thread_id') or '',
                    'sender': a.get('source_sender') or ''})
    for e in events or []:
        if e.get('_briefing_canceled'):
            continue
        title = e.get('title') or ''
        if not _surfaced(e, last_digest_sent_at):
            continue
        if is_gear_theme(title):
            out.append({'kind': 'gear', 'priority': 1, 'text': title,
                        'kid': _sms_kid(e),
                        'key': e.get('event_id') or '',
                        'source': e.get('source_email_id') or '',
                        'thread': e.get('thread_id') or '',
                        'sender': e.get('source_sender') or ''})
        elif is_schedule_shift(title):
            out.append({'kind': 'schedule_shift', 'priority': 2,
                        'text': title,
                        'kid': _sms_kid(e),
                        'key': e.get('event_id') or '',
                        'source': e.get('source_email_id') or '',
                        'thread': e.get('thread_id') or '',
                        'sender': e.get('source_sender') or ''})
    out.sort(key=lambda i: i['priority'])
    return _consolidate(out)


# A task starting with a connective is by construction not a standalone
# task — it's a fragment of a sibling instruction the parser split off
# ("Alternatively, mail a check...", backtest 2026-06-14). Never text it.
_FRAGMENT_LEADS = re.compile(
    r'^\s*(alternatively|also|additionally|otherwise|or,|and,|'
    r'if needed|if necessary|optionally)\b', re.IGNORECASE)


def _is_fragment_task(task: str) -> bool:
    return bool(_FRAGMENT_LEADS.match(task or ''))


def _content_words(text: str) -> set:
    return {w for w in re.findall(r'[a-z0-9]+', (text or '').lower())
            if len(w) > 2}


# Labels that name no particular child. A value from this set is not a
# kid claim, so it can never make two items "about different kids".
_GENERIC_KID_LABELS = frozenset({
    'family', 'unknown', 'both', 'kids', 'the kids', 'all', 'everyone',
    'both kids', 'all kids', 'household', 'n/a', 'none'})


def _kid_set(kid: str) -> set:
    """The named children in a child_name value. child_name can be a raw
    comma-joined list ("Jack,Lucie"); generic labels and blanks yield the
    EMPTY set, which means "no claim about which child" (same convention
    as database._kid_scope_set)."""
    names = {n.strip().lower() for n in (kid or '').split(',')}
    return {n for n in names if n and n not in _GENERIC_KID_LABELS}


def _different_kids(a: dict, b: dict) -> bool:
    """True only when both items name children AND share none. An empty
    (generic/unknown) side is never "different" — it may well BE the other
    kid, and collapsing a generic twin into a named one is the behavior
    the dedup rules were written for."""
    ka, kb = _kid_set(a.get('kid')), _kid_set(b.get('kid'))
    return bool(ka and kb and ka.isdisjoint(kb))


def _consolidate(items: list) -> list:
    """Collapse multiple extracted rows about the same real-world thing to
    ONE text-worthy item (backtest 2026-07-11 findings: a tuition email
    shredded into three 'tasks'; Team Day arriving as an action AND an
    event). Items are pre-sorted by priority; the first survivor wins.
      1. Same source email OR same Gmail thread -> one item (billing
         reminder threads spread one obligation across several messages;
         2026-07-12 backtest re-review proved source-only grouping missed
         the ECFS tuition cluster because each fragment came from a
         different email in the thread).
      2. Same normalized text -> one item (duplicate extraction rows).
      3. Word-containment overlap >= 0.6 -> one item (action vs event
         phrasings of the same thing, e.g. 'Dress Lucie ... for Favorite
         Team Day' vs 'Favorite Team Day (Theme Day Week 2)').

    NONE of the three rules applies to two items that name DIFFERENT
    children (2026-08-11: one Jr Olympics email assigned Lucie to the
    white team and Jack to the green team; both landed on the same Gmail
    thread with near-identical titles, so rules 1 and 3 each independently
    deleted Jack and the night's text named one kid of two). Every rule
    here answers "is this the same obligation said twice" — and one
    obligation per child is two obligations, whatever it arrived on. A
    per-kid twin is the one shape where a duplicate costs a sentence and a
    drop costs a child, so the kid check runs first and wins."""
    survivors = []
    for i in items:
        src = i.get('source') or ''
        thread = i.get('thread') or ''
        norm = _clean(i['text']).lower()
        words = _content_words(i['text'])
        duplicate = False
        for s in survivors:
            if _different_kids(i, s):
                continue
            if src and src == (s.get('source') or ''):
                duplicate = True
                break
            if thread and thread == (s.get('thread') or ''):
                duplicate = True
                break
            if norm == _clean(s['text']).lower():
                duplicate = True
                break
            s_words = _content_words(s['text'])
            smaller = min(len(words), len(s_words)) or 1
            if len(words & s_words) / smaller >= 0.6:
                duplicate = True
                break
        if duplicate:
            continue
        survivors.append(i)
    return survivors


# ---------------------------------------------------------------------------
# Copy builder (SMS PRD 3.2 — deterministic, no links, no emoji, periods)
# ---------------------------------------------------------------------------

def _clean(text: str) -> str:
    """One line, no em-dashes, no trailing period (templates add their own)."""
    t = re.sub(r'\s+', ' ', (text or '')).strip()
    t = t.replace('—', '-').replace('–', '-')
    return t.rstrip('.').strip()


def _fit(body: str, limit: int) -> str:
    """Word-boundary truncation. Only used when a title blows the budget.
    If the cut would land inside a parenthetical (the Magnus Health forms
    list), cut before the parenthetical opens — an ellipsis mid-list reads
    broken on a lock screen."""
    if len(body) <= limit:
        return body
    cut = body[:limit - 3]
    if cut.count('(') > cut.count(')'):
        cut = cut[:cut.rfind('(')].rstrip().rstrip(',')
    elif ' ' in cut:
        cut = cut.rsplit(' ', 1)[0]
    return cut + '...'


def _kid_names(kid: str) -> list:
    """The real child names in a child_name value, in order. Generic
    labels ('Unknown', 'Family', 'Both', ...) name nobody and are dropped,
    so they can never print as if they were a child (founder 2026-10-02:
    the 8pm texts said "Unknown" far too often)."""
    names = []
    for n in (kid or '').split(','):
        n = n.strip()
        if n and n.lower() not in _GENERIC_KID_LABELS and n not in names:
            names.append(n)
    return names


def _kid_phrase(kid: str) -> str:
    """child_name can be a raw comma-joined list ("Jack,Lucie") — never
    let that leak into a sentence (pilot night one, 2026-07-14). Two kids
    read as 'Jack and Lucie'; three or more as 'the kids'. A generic
    label ('Unknown', 'Family') is no name at all: the sentence simply
    leaves the kid out."""
    names = _kid_names(kid)
    if not names:
        return ''
    if len(names) == 1:
        return names[0]
    if len(names) == 2:
        return f"{names[0]} and {names[1]}"
    return 'the kids'


# Camp/school admin suffixes that mean nothing at 8pm ("Water Day
# (Week 3)"). Trailing parenthetical only, conservative patterns.
_ADMIN_PARENS = re.compile(
    r'\s*\((?:theme day\s*)?(?:week|session|day)\s*\d+[^)]*\)\s*$',
    re.IGNORECASE)


def _without_trailing_kid(text: str, label: str) -> str:
    """Under a 'Luca:' label, a task ending 'for Luca' says the name
    twice. Drop only that exact trailing phrase."""
    if not label:
        return text
    trimmed = re.sub(r'\s+for\s+' + re.escape(label) + r'\s*$', '', text,
                     flags=re.IGNORECASE).strip()
    return trimmed or text


def _strip_admin_parens(title: str) -> str:
    return _ADMIN_PARENS.sub('', title or '').strip()


# ---------------------------------------------------------------------------
# School / program label (founder 2026-10-02: "Just don't say anything if we
# don't know the kid. Don't write family. Name the school or program and
# that will cover the specifics.") Only used on an item that names no kid.
# Precision over recall: no confident name means no label at all.
# ---------------------------------------------------------------------------

# Bulk-mail labels stripped from a sender domain before matching
# (news.ecfs.org reads as ecfs). Same idea as digest_sender's list.
_DOMAIN_NOISE = frozenset({
    'mg', 'mail', 'email', 'news', 'newsletter', 'updates', 'marketing',
    'www', 'em', 'e', 'send', 'smtp', 'list', 'lists', 'reply', 'noreply',
    'notify', 'notifications', 'bounce', 'mailer', 'campaigns', 't', 'm',
    'k12', 'org', 'com', 'net', 'edu', 'us', 'ny', 'nyc'})

# Words too generic to prove a program is already named in a title.
_PROGRAM_GENERIC_WORDS = frozenset({
    'school', 'schools', 'camp', 'day', 'country', 'academy', 'center',
    'centre', 'club', 'the', 'and', 'for', 'of', 'at', 'summer', 'program',
    'elementary', 'middle', 'high', 'lower', 'upper', 'early', 'learning',
    'public', 'district', 'preschool', 'nursery', 'team', 'league'})


_LOOSE_ORG_WORDS = frozenset({
    'team', 'group', 'office', 'services', 'inc', 'llc', 'co', 'corp',
    'company', 'department', 'summer', 'health', 'medical', 'sunday',
    'collective', 'cooperative', 'coop', 'society', 'council', 'committee'})


def _squash(text: str) -> str:
    return re.sub(r'[^a-z0-9]', '', (text or '').lower())


def _registered_programs(children) -> list:
    """Schools, camps and programs the family typed, in order."""
    names, seen = [], set()
    for c in children or []:
        if not isinstance(c, dict):
            continue
        cands = []
        for field in ('school', 'camp'):
            v = c.get(field)
            if isinstance(v, str):
                cands.extend(p.strip() for p in v.split(','))
        for prog in c.get('programs') or []:
            if isinstance(prog, dict):
                cands.append((prog.get('name') or '').strip())
        for nm in cands:
            if nm and len(_squash(nm)) >= 4 and nm.lower() not in seen:
                seen.add(nm.lower())
                names.append(nm)
    return names


def _domain_tokens(sender: str) -> set:
    m = re.search(r'@([a-z0-9.\-]+)', (sender or '').lower())
    if not m:
        return set()
    labels = [l for l in m.group(1).strip('.').split('.') if l]
    body = [_squash(l) for l in labels[:-1] if l not in _DOMAIN_NOISE]
    body = [b for b in body if b]
    toks = set(body)
    if body:
        toks.add(''.join(body))
    return {t for t in toks if len(t) >= 3}


def _program_from_registered(sender: str, registered: list) -> str:
    """The family's own typed school/camp whose name matches the sender's
    domain (ecfs.org -> 'Ethical Culture Fieldston School' via ECFS)."""
    toks = _domain_tokens(sender)
    if not toks:
        return ''
    for name in registered:
        sq = _squash(name)
        words = [w for w in re.split(r'[^A-Za-z0-9]+', name) if w]
        acro = ''.join(w[0] for w in words).lower() if len(words) >= 3 else ''
        for t in toks:
            if t == sq or (len(t) >= 5 and (t in sq or sq in t)) \
                    or (acro and t == acro):
                return name
    return ''


def _program_from_display_name(sender: str) -> str:
    """'Riverside School <office@...>' -> 'Riverside School'. Only when the
    display name carries an org word, so a person's name never prints."""
    m = re.match(r'^\s*"?([^"<]+?)"?\s*<', sender or '')
    if not m:
        return ''
    name = m.group(1).strip()
    if not name or '@' in name or len(name) > 40:
        return ''
    try:
        from digest_sender import DigestSender
        org_words = DigestSender._ORG_NAME_TOKENS
    except Exception:
        return ''
    # Words too loose to prove a school or program on their own: a brand's
    # "Customer Team" or "Health Services" must never name a kid's class.
    org_words = org_words - _LOOSE_ORG_WORDS
    words = {w for w in re.split(r'[^a-z0-9]+', name.lower()) if w}
    if not any(w in org_words or w.rstrip('s') in org_words for w in words):
        return ''
    try:
        from camp_detection import display_name_is_person_role
        if display_name_is_person_role(name):
            return ''
    except Exception:
        pass
    return name


def _text_names_program(program: str, text: str) -> bool:
    low = ' ' + re.sub(r'[^a-z0-9]+', ' ', (text or '').lower()) + ' '
    if f" {re.sub(r'[^a-z0-9]+', ' ', program.lower()).strip()} " in low:
        return True
    words = [w for w in re.split(r'[^A-Za-z0-9]+', program)
             if len(w) >= 3 and w.lower() not in _PROGRAM_GENERIC_WORDS]
    # Every distinctive word, not any: 'Swim class' does not name
    # 'Imagine Swim' (founder's own example), 'Camp Ramapo pickup' does.
    if words and all(f' {w.lower()} ' in low for w in words):
        return True
    words = [w for w in re.split(r'[^A-Za-z0-9]+', program) if w]
    acro = ''.join(w[0] for w in words).lower() if len(words) >= 3 else ''
    return bool(acro) and f' {acro} ' in low


def program_for(item: dict, registered: list) -> str:
    """School or program to name on an item with no kid, or ''."""
    sender = item.get('sender') or ''
    program = (_program_from_registered(sender, registered)
               or _program_from_display_name(sender))
    if not program or _text_names_program(program, item.get('text') or ''):
        return ''
    return program


def attach_programs(items: list, children) -> list:
    """Stamp item['program'] on every item that names no kid. Fail-open."""
    try:
        registered = _registered_programs(children)
        for it in items or []:
            if not _kid_names(it.get('kid')):
                it['program'] = program_for(it, registered)
    except Exception as e:                         # noqa: BLE001
        print(f"[sms-moment] program label skipped (non-fatal): {e}")
    return items


def _program_phrase(title: str, program: str) -> str:
    """Fold the school or program into the thing itself, the way a parent
    says it: 'Imagine Swim' + 'Swim class' -> 'Imagine swim class'
    (founder 2026-10-02). With no shared words: 'Water Day at Imagine
    Swim'. No program: the title alone."""
    title = (title or '').strip()
    program = (program or '').strip()
    if not program:
        return title
    tw, pw = title.split(), program.split()
    for k in range(min(len(tw), len(pw)), 0, -1):
        if [w.lower() for w in pw[-k:]] == [w.lower() for w in tw[:k]]:
            words = pw[:-k] + [tw[0].lower()] + tw[1:] if k == 1 \
                else pw[:-k] + tw
            return ' '.join(words)
    return f"{title} at {program}"


def _with_program(item: dict) -> str:
    """A to-do's text, with 'for <program>' when no kid is named."""
    text = _clean(item.get('text'))
    program = '' if _kid_names(item.get('kid')) else \
        (item.get('program') or '').strip()
    return f"{text} for {program}" if program else text


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:] if text else text


# When the theme itself names the gear, say the gear (PRD 3.2 locked
# example: "Pack Sam's swimsuit and towel tonight."). First match wins;
# deterministic, no guessing beyond the theme's own meaning.
_GEAR_SUGGESTIONS = (
    (re.compile(r'water day|splash day|swim', re.I),
     'Pack swimsuits and towels'),
    (re.compile(r'pajama|pyjama', re.I), 'Lay out pajamas'),
    (re.compile(r'jersey|team day', re.I), 'Lay out the team jersey'),
    (re.compile(r'costume|dress as', re.I), 'Get the costume ready'),
    (re.compile(r'hat day', re.I), 'Pick out a hat'),
    (re.compile(r'silly sock', re.I), 'Pick out silly socks'),
)


def _single_line(item: dict) -> str:
    """The message body (no prefix) for one qualifying item."""
    kind, text, kid = item['kind'], _clean(item['text']), item['kid']
    kids = _kid_phrase(kid)
    if kind == 'form_due':
        # NO GENERIC ADVICE SUFFIX (founder 2026-07-30). "Return Jack's
        # library books. Worth doing tonight." is simply wrong: you don't
        # RETURN library books tonight, you leave them by the door tonight
        # and return them tomorrow. Any generic suffix would have to be
        # true for every task shape it gets bolted onto (return, pay,
        # sign, RSVP, email the teacher, pack a lunch), and picking the
        # right verb per shape is exactly the rule-stacking that has been
        # generating unforced errors all week. The deadline alone is
        # complete, always true, and shorter.
        #
        # This DELETES two rules and adds none: the suffix itself, and the
        # len<=60 heuristic that existed only to suppress the suffix when
        # it garbled a long task (a patch for this same defect class).
        #
        # Gear items keep their suggestion ("Pack swimsuits and towels")
        # because those are CONTENT-MATCHED per regex, not generic advice
        # attached to whatever happened to arrive.
        return f"Due tomorrow: {_with_program(item)}."
    if kind == 'gear':
        # NEWS FIRST (founder 2026-07-28). A lock screen truncates around
        # 100 chars, so the first words must be the thing she needs to
        # know; the brand moves to a signature (see build_moment_text).
        title = _strip_admin_parens(text)
        if not kids:
            # No kid known: say nothing about who, and name the school or
            # program inside the sentence (founder 2026-10-02: "Pack
            # swimsuits and towels for Imagine swim class").
            thing = _program_phrase(title, item.get('program'))
            for pattern, suggestion in _GEAR_SUGGESTIONS:
                if pattern.search(title):
                    return f"{suggestion} for {thing} tomorrow."
            return f"Lay out what's needed for {thing} tomorrow."
        for pattern, suggestion in _GEAR_SUGGESTIONS:
            if pattern.search(title):
                return f"{title} tomorrow! {suggestion} for {kids} tonight."
        verb = 'needs' if len(_kid_names(kid)) == 1 else 'need'
        return f"{title} tomorrow! Lay out what {kids} {verb} tonight."
    # schedule_shift
    if kids:
        return f"{text} tomorrow for {kids}."
    return f"{_cap(_program_phrase(text, item.get('program')))} tomorrow."


def build_moment_text(items: list, first_ever: bool = False) -> str:
    """Compose the one nightly text. One item = full sentence form. Two or
    more = compact list pointing back at the digest ('today's DailyNest' is
    correct by construction: the surfaced rule guarantees every named item
    already appeared in a sent digest)."""
    if not items:
        return ''
    suffix = FIRST_TEXT_SUFFIX if first_ever else ''
    # BRAND AS SIGNATURE, not prefix (founder 2026-07-28). A lock screen
    # truncates around 100 chars, so the opening words must be the news,
    # not our name. The signature still identifies the sender for the
    # majority who never save the contact (and keeps toll-free traffic
    # identifiable), it just stops eating the preview.
    budget = SMS_CHAR_LIMIT - len(suffix) - len(SIGNATURE)
    if len(items) == 1:
        return (_fit(_single_line(items[0]), budget) + SIGNATURE + suffix)

    # Multi-item nights NAME EVERY ITEM (founder 2026-07-28: "do not
    # write things like 'plus 1 more' ... that is completely unhelpful").
    # A count forces her to go open the digest at 8pm, which defeats the
    # entire point of the text. If naming everything runs past one SMS
    # segment, the phone concatenates — a longer complete text beats a
    # short useless one. No truncation, no counting, brand exactly once.
    #
    # Consecutive form_due items share ONE "Due tomorrow:", grouped BY KID
    # (founder 2026-08-04: a 4-form night for two kids -- Luca, Charles,
    # Charles, Luca -- read as one undifferentiated paragraph; she has to
    # parse every sentence to tell who each task is for. Grouping by kid
    # matches how she actually works the list: "what do I need to do for
    # Luca, what do I need to do for Charles"). Kid-group order follows
    # first-seen order in the run; items never reorder within their own
    # kid's items. gear/schedule_shift items keep their own full per-item
    # framing -- only form_due's is a bare, poolable deadline statement.
    # Grouping only CONSECUTIVE runs (not a global regroup) preserves
    # whatever order the items already carry.
    parts = []
    pending_forms = []

    def _flush_forms():
        if not pending_forms:
            return
        if len(pending_forms) == 1:
            parts.append(_single_line(pending_forms[0]))
            pending_forms.clear()
            return
        # Group on the PRINTED kid label, so 'Unknown', 'Family' and blank
        # are one unlabeled group; their school or program rides inside
        # each line instead ("Pay the lunch balance for Riverside").
        groups, by_key = [], {}
        for it in pending_forms:
            key = _kid_phrase(it.get('kid'))
            if key not in by_key:
                by_key[key] = []
                groups.append(key)
            by_key[key].append(it)
        if len(groups) == 1:
            # Same kid (or all unlabeled) -- no label adds anything.
            bodies = '. '.join(_with_program(it) for it in pending_forms)
            parts.append(f"Due tomorrow: {bodies}.")
        else:
            # Unlabeled items lead, straight after "Due tomorrow:", so a
            # name never seems to own the line that follows it.
            if '' in by_key:
                groups.remove('')
                groups.insert(0, '')
            sections = []
            for label in groups:
                bodies = '. '.join(
                    _without_trailing_kid(_with_program(it), label)
                    for it in by_key[label])
                sections.append(f"{label}: {bodies}." if label
                                else f"{bodies}.")
            lead = 'Due tomorrow: ' if groups[0] == '' else 'Due tomorrow, '
            parts.append(lead + ' '.join(sections))
        pending_forms.clear()

    for it in items:
        if it.get('kind') == 'form_due':
            pending_forms.append(it)
        else:
            _flush_forms()
            parts.append(_single_line(it))
    _flush_forms()

    body = ' '.join(parts)
    return body + SIGNATURE + suffix


# ---------------------------------------------------------------------------
# Window + evaluation
# ---------------------------------------------------------------------------

def _local_now(tz_name: str, now: datetime = None):
    """The user's local now, or None on ANY tz problem. A None here means
    skip — never fall back to a default timezone (red-team requirement)."""
    if not pytz or not (tz_name or '').strip():
        return None
    try:
        tz = pytz.timezone(tz_name.strip())
    except Exception:                                 # noqa: BLE001
        return None
    if now is not None:
        if now.tzinfo is None:
            return None   # naive 'now' is a programming error; skip
        return now.astimezone(tz)
    return datetime.now(tz)


def in_send_window(local_dt: datetime) -> bool:
    minutes = local_dt.hour * 60 + local_dt.minute
    return WINDOW_START_MIN <= minutes <= WINDOW_END_MIN


def evaluate_user(db, user: dict, now: datetime = None) -> dict:
    """Full audit of whether/what we'd text this user tonight. Powers both
    the admin preview endpoint (read-only, any time of day) and the tick
    (which additionally requires the send window + an idempotency claim).

    Gates are REPORTED but do not stop item evaluation — the whole point of
    the preview is verifying tonight's copy while the send flags are still
    OFF (PRD 3.3 / build-order step 6). would_send is True only when every
    gate passes AND items qualify AND today is unclaimed; the tick
    additionally re-checks both env flags before it even iterates users, so
    this looseness cannot cause a send. The one hard stop is an invalid
    timezone: without it, 'tomorrow' is undefined. Never raises."""
    out = {'email': (user.get('email') or ''), 'gates': {}, 'items': [],
           'would_send': False, 'body': '', 'skip_reason': None,
           'in_window_now': False, 'already_claimed_today': False}
    g = out['gates']
    g['sms_enabled'] = sms_service.sms_enabled()
    g['moments_enabled'] = sms_moments_enabled()
    g['in_pilot'] = user_in_pilot(user.get('email'))
    g['has_phone'] = bool((user.get('phone') or '').strip())
    g['opted_in'] = bool(user.get('sms_opted_in_at'))

    local = _local_now(user.get('timezone'), now)
    g['timezone_valid'] = local is not None
    if local is None:
        out['skip_reason'] = 'gate:timezone_valid'
        return out

    out['in_window_now'] = in_send_window(local)
    local_today = local.strftime('%Y-%m-%d')
    tomorrow = (local + timedelta(days=1)).strftime('%Y-%m-%d')
    out['local_now'] = local.strftime('%Y-%m-%d %H:%M %Z')
    out['tomorrow'] = tomorrow

    out['already_claimed_today'] = bool(
        db.get_sms_moment(user['id'], local_today, PURPOSE))

    last_sent = db.get_last_digest_sent_at(user['id'])
    last_sent = _ts_str(last_sent) or None
    out['last_digest_sent_at'] = last_sent
    events = db.get_moment_candidate_events(user['id'], tomorrow)
    actions = db.get_moment_candidate_actions(user['id'], tomorrow)
    try:
        events, actions = db.annotate_sms_candidates(
            user['id'], events, actions)
    except (AttributeError, TypeError):
        # Older test doubles and rollback-compatible Database implementations
        # have no shared-state helper. Their candidate behavior is unchanged.
        pass
    out['raw_candidates'] = {'events': len(events), 'actions': len(actions)}
    items = qualify_items(events, actions, last_sent)
    try:
        children = db.get_user_children(user['id'])
    except Exception:                              # noqa: BLE001
        children = []
    attach_programs(items, children)
    out['items'] = items
    if items:
        first_ever = db.count_sent_sms_moments(user['id']) == 0
        out['first_ever'] = first_ever
        out['body'] = build_moment_text(items, first_ever=first_ever)

    failed_gate = next((name for name, ok in g.items() if not ok), None)
    if failed_gate:
        out['skip_reason'] = f'gate:{failed_gate}'
    elif out['already_claimed_today']:
        out['skip_reason'] = 'already_claimed_today'
    elif not items:
        out['skip_reason'] = 'no_qualifying_items'
    else:
        out['would_send'] = True
    return out


# ---------------------------------------------------------------------------
# Backtest — replay the qualifier over past days so the pilot's premise can
# be reviewed on a month of real data before the first live send. Read-only.
# Approximations (both stated in the response): the surfaced rule uses a
# midnight cutoff instead of each historical digest's actual sent_at, and
# items dismissed/hidden SINCE then are excluded (they can't be un-filtered
# retroactively), so the replay slightly under-reports.
# ---------------------------------------------------------------------------

def backtest_user(db, user: dict, days: int = 14) -> dict:
    """For each of the past `days` evenings: the text that WOULD have sent
    (or silence). Sends nothing, claims nothing. Never raises."""
    local_now = _local_now(user.get('timezone'))
    if local_now is None:
        return {'ok': False, 'error': 'invalid_timezone'}
    try:
        days = max(1, min(int(days or 14), 30))
    except (TypeError, ValueError):
        days = 14
    try:
        children = db.get_user_children(user['id'])
    except Exception:                              # noqa: BLE001
        children = []
    evenings = []
    for n in range(days, 0, -1):
        evening = local_now - timedelta(days=n)
        evening_str = evening.strftime('%Y-%m-%d')
        target = (evening + timedelta(days=1)).strftime('%Y-%m-%d')
        events = db.get_moment_candidate_events(user['id'], target)
        actions = db.get_moment_candidate_actions(user['id'], target)
        try:
            events, actions = db.annotate_sms_candidates(
                user['id'], events, actions)
        except (AttributeError, TypeError):
            pass
        # Midnight-of-target cutoff stands in for "was in a digest by that
        # evening" (created_at is UTC CURRENT_TIMESTAMP; string compare).
        cutoff = f"{target} 00:00:00"
        items = attach_programs(qualify_items(events, actions, cutoff),
                                children)
        evenings.append({
            'evening': evening_str,
            'covers': target,
            'would_text': bool(items),
            'body': build_moment_text(items) if items else '',
            'items': items,
        })
    texted = [e for e in evenings if e['would_text']]
    return {
        'ok': True,
        'days': days,
        'nights_with_text': len(texted),
        'silent_nights': days - len(texted),
        'evenings': evenings,
        'caveats': ('Surfaced rule approximated with a midnight cutoff; '
                    'items dismissed or hidden since then are excluded, so '
                    'this slightly under-reports what would have sent.'),
    }


# ---------------------------------------------------------------------------
# Founder SMS recap — at most ONE actionable email per Eastern day.
# Used to fire once per local 08:00-08:59 window (ET, then CT, then PT).
# Founder 2026-08-28: send one recap a day, all in one.
# In the 08:00-11:59 ET morning window (so a missed 8am tick still
# sends, but a restart at 10pm never mails a preview of a night that is
# already over), evaluate every opted-in parent before queuing a recap.
# Email, never SMS.
# ---------------------------------------------------------------------------

RECAP_AFTER_HOUR_ET = 8
# ...and never past noon ET. The letter's entire content is "here is
# tonight's text, flag it before tonight", which stops being true once
# the 8pm windows have passed. With no upper bound, the FIRST tick of a
# restarted process sends it at whatever hour that happens to be: on
# 2026-08-27 the recap landed at 22:37 ET, after four of the five texts
# it previewed had already gone out. Checked BEFORE the claim, so a
# missed morning spends nothing and the next 8am recap sends normally.
RECAP_BEFORE_HOUR_ET = 12
DAILY_RECAP_PURPOSE = 'daily_recap'
DAILY_RECAP_CAMPAIGN = 'founder_sms_recap'
FOUNDER_RECAP_EMAIL = 'alixgrosbard@gmail.com'
FOUNDER_RECAP_USER = '__founder_sms_recap__'
# Kept so older tests / comments still resolve. The recap no longer
# claims per user at 8am local — evening texts use PURPOSE ('right_moment').
MORNING_PURPOSE = 'morning_preview'


def _founder_et(now: datetime = None):
    """Eastern now, or None if we cannot say (naive clock, missing pytz)."""
    if not pytz:
        return None
    et = pytz.timezone('America/New_York')
    if now is None:
        return datetime.now(et)
    if now.tzinfo is None:
        return None
    return now.astimezone(et)


def _daily_recap_lock_id(db) -> str:
    """A real user id when the founder row exists (Postgres FK-safe).
    Tests without that row fall back to a sentinel; live SQLite does
    not enforce the users(id) reference."""
    try:
        getter = getattr(db, 'get_user_by_email', None)
        if getter:
            row = getter(FOUNDER_RECAP_EMAIL) or {}
            uid = (row.get('id') or '').strip()
            if uid:
                return uid
    except Exception:
        pass
    return FOUNDER_RECAP_USER


def _html_esc(value) -> str:
    return _html_mod.escape(str(value if value is not None else ''), quote=True)


def _report_shows_text(ev: dict) -> bool:
    """True when the recap prints this user's text instead of a silent
    night. `would_send` alone is not that question: a user whose text has
    ALREADY gone (their evening window sits behind ET's morning, or the
    recap itself is running late) reports already_claimed_today, and the
    body still shows what was sent. The subject count and the body must
    answer this the same way -- they disagreed on 2026-08-27, where the
    subject said 1 queued over a body carrying 5 texts."""
    return bool(ev.get('would_send') or
                (ev.get('items') and
                 ev.get('skip_reason') == 'already_claimed_today'))


def _morning_report_html(ev: dict) -> str:
    if _report_shows_text(ev):
        items_rows = ''.join(
            f"<li>{_html_esc(str(i['kind']).replace('_', ' '))}: {_html_esc(str(i['text']))}"
            f"{' (' + _html_esc(_kid_phrase(i['kid'])) + ')' if _kid_phrase(i['kid']) else ''}</li>"
            for i in ev['items'])
        return (
            f"<p><strong>Tonight's text (around 8pm):</strong></p>"
            f"<p style=\"font-size:16px;background:#f6f6f6;padding:12px;"
            f"border-radius:8px;\">{_html_esc(str(ev['body']))}</p>"
            f"<p>Qualifying items for {_html_esc(str(ev.get('tomorrow', 'tomorrow')))}:</p>"
            f"<ul>{items_rows}</ul>"
            f"<p>If any of this is wrong (kid, day, item), that's a pilot "
            f"finding — flag it before tonight.</p>")
    return (
        f"<p><strong>Silent night.</strong> No prep-style item for "
        f"{_html_esc(str(ev.get('tomorrow', 'tomorrow')))} qualified "
        f"(reason: {_html_esc(str(ev['skip_reason']))}). No text will send tonight. "
        f"If your digest DOES show something prep-worthy for tomorrow, "
        f"that's a missed-qualifier pilot finding.</p>")


def _deliver_daily_recap(db, row, result):
    """Retry the frozen founder email under the caller's same-day window gate.

    This has its own campaign: account-alert retries must never send an
    expired SMS preview outside the morning review window. SQLite's claim
    helper excludes concurrent senders and reclaims crashed claims after
    15 minutes; the stable provider key covers an uncertain first send.
    """
    import email_service
    payload = json.loads(row['eligibility'])
    day = row['episode_id']
    claimed = db.insert_lifecycle_send(
        id=str(uuid.uuid4()), user_id=FOUNDER_RECAP_USER,
        campaign=DAILY_RECAP_CAMPAIGN, step=DAILY_RECAP_PURPOSE,
        episode_id=day, trigger='sms_morning_recap',
        template_version='sms-recap-1', eligibility=row['eligibility'],
        send_status='claimed')
    if not claimed:
        reason = ('already_sent_today' if row['send_status'] == 'sent'
                  else 'recap_in_flight')
        result['skipped'].append(('*', reason))
        return result
    try:
        receipt = email_service.send_email(
            **payload['message'], idempotency_key=f'founder:sms-recap:{day}')
        provider_id = receipt.get('id') if isinstance(receipt, dict) else None
        if not isinstance(provider_id, str) or not provider_id.strip():
            raise RuntimeError('SMS recap provider did not confirm acceptance')
        db.update_lifecycle_send_status(
            FOUNDER_RECAP_USER, DAILY_RECAP_CAMPAIGN, DAILY_RECAP_PURPOSE,
            day, 'sent', provider_id)
        result['emailed'] = payload['emails']
        print(f"[sms-moment] daily recap emailed queued={len(payload['emails'])}")
    except Exception as exc:
        db.update_lifecycle_send_status(
            FOUNDER_RECAP_USER, DAILY_RECAP_CAMPAIGN, DAILY_RECAP_PURPOSE,
            day, 'failed')
        result['skipped'].append(('*', 'email_failed'))
        print(f'[sms-moment] daily recap failed: {type(exc).__name__}')
    return result


def run_morning_report_tick(db, now: datetime = None) -> dict:
    """One founder email per Eastern day when at least one draft needs review.
    Silent accounts are omitted. Evaluates every timezone and sends only in the
    08:00-11:59 ET window, so a missed 8am tick still catches up but a
    late restart cannot mail a preview of a night already spent. Freeze a
    nonempty report, atomically claim, then send; retry an unconfirmed send
    only within that day's morning window. Never raises."""
    result = {'ran': False, 'emailed': [], 'skipped': []}
    try:
        if not sms_service.sms_enabled() or not sms_moments_enabled():
            result['skipped'].append(('*', 'flags_off'))
            return result
        result['ran'] = True

        et = _founder_et(now)
        if et is None:
            result['skipped'].append(('*', 'bad_clock'))
            return result
        if et.hour < RECAP_AFTER_HOUR_ET:
            result['skipped'].append(('*', 'before_recap_hour'))
            return result
        if et.hour >= RECAP_BEFORE_HOUR_ET:
            result['skipped'].append(('*', 'after_recap_window'))
            return result

        et_date = et.strftime('%Y-%m-%d')
        row = db.get_lifecycle_send(
            FOUNDER_RECAP_USER, DAILY_RECAP_CAMPAIGN,
            DAILY_RECAP_PURPOSE, et_date)
        if row:
            return _deliver_daily_recap(db, row, result)
        # Respect a recap already sent by the pre-queue implementation.
        # An old unconfirmed claim may already have reached the provider;
        # without a saved payload/key it cannot safely be replayed.
        lock_id = _daily_recap_lock_id(db)
        legacy = db.get_sms_moment(lock_id, et_date, DAILY_RECAP_PURPOSE)
        if legacy and legacy.get('status') != 'skipped':
            reason = ('already_sent_today' if legacy.get('status') == 'sent'
                      else 'legacy_recap_unconfirmed')
            result['skipped'].append(('*', reason))
            return result

        users = db.get_sms_optin_users() or []
        if not users:
            result['skipped'].append(('*', 'no_optin_users'))
            return result
        cohort = []
        for user in users:
            email = user.get('email') or ''
            local = _local_now(user.get('timezone'), now)
            if local is None:
                result['skipped'].append((email, 'bad_timezone'))
                continue
            cohort.append((user, evaluate_user(db, user, now)))
        if not cohort:
            result['skipped'].append(('*', 'no_reportable_users'))
            return result

        reportable = [(u, ev) for u, ev in cohort if _report_shows_text(ev)]
        if not reportable:
            result['skipped'].append(('*', 'no_texts_to_review'))
            return result

        queued = len(reportable)
        sections = ''.join(
            f"<h3 style=\"margin:18px 0 6px;\">{_html_esc(str(u.get('email') or ''))}</h3>"
            + _morning_report_html(ev)
            for u, ev in reportable)
        subject = (f"Review {queued} SMS draft"
                   f"{'' if queued == 1 else 's'} before 8pm ET")
        import email_service
        payload = {
            'emails': [u.get('email') for u, _ in reportable],
            'message': {
                'to': os.environ.get('NOTIFY_EMAIL', FOUNDER_RECAP_EMAIL),
                'subject': subject, 'html_body': sections,
                'from_email': getattr(email_service, 'FROM_EMAIL', None),
                'from_name': getattr(email_service, 'FROM_NAME', None),
            },
        }
        db.insert_lifecycle_send_if_absent(
            id=str(uuid.uuid4()), user_id=FOUNDER_RECAP_USER,
            campaign=DAILY_RECAP_CAMPAIGN, step=DAILY_RECAP_PURPOSE,
            episode_id=et_date, trigger='sms_morning_recap',
            template_version='sms-recap-1', eligibility=json.dumps(payload),
            send_status='queued')
        row = db.get_lifecycle_send(
            FOUNDER_RECAP_USER, DAILY_RECAP_CAMPAIGN,
            DAILY_RECAP_PURPOSE, et_date)
        if row:
            return _deliver_daily_recap(db, row, result)
        result['skipped'].append(('*', 'recap_queue_failed'))
        return result
    except Exception as e:                            # noqa: BLE001
        print(f"[sms-moment] morning tick raised: {type(e).__name__}: {e}")
        return result


# ---------------------------------------------------------------------------
# The tick (called every 15 min by the web-service scheduler; NEVER by
# catch-up or rescue paths)
# ---------------------------------------------------------------------------

def run_moment_tick(db, now: datetime = None) -> dict:
    """One scheduler tick. Iterates the PILOT ALLOWLIST (not all users — the
    allowlist is the outer boundary during the pilot), sends to those in
    their window with a qualifying tomorrow, exactly once per local day.
    Never raises."""
    result = {'ran': False, 'sent': [], 'skipped': [], 'aborted': None}
    try:
        if not sms_service.sms_enabled() or not sms_moments_enabled():
            result['aborted'] = 'flags_off'
            return result
        result['ran'] = True

        eligible = []
        # Open beta: iterate users who personally opted in — consent is
        # membership. Never the whole user table.
        for user in db.get_sms_optin_users():
            email = user.get('email') or ''
            ev = evaluate_user(db, user, now)
            if not ev['would_send']:
                result['skipped'].append((email, ev['skip_reason']))
                continue
            if not ev['in_window_now']:
                result['skipped'].append((email, 'outside_window'))
                continue
            eligible.append((user, ev))

        # Circuit breaker: the pilot is 1 user; >TICK_MAX_SENDS eligible
        # means a gate broke. Abort the whole tick, send nothing.
        if len(eligible) > TICK_MAX_SENDS:
            result['aborted'] = f'circuit_breaker_{len(eligible)}_eligible'
            print(f"[sms-moment] ABORT: {len(eligible)} eligible users in "
                  f"one tick (cap {TICK_MAX_SENDS}) — a gate broke; "
                  f"sending nothing")
            return result

        for user, ev in eligible:
            local = _local_now(user.get('timezone'), now)
            local_today = local.strftime('%Y-%m-%d')
            keys = json.dumps([i['key'] for i in ev['items']])
            if not db.claim_sms_moment(user['id'], local_today, PURPOSE, keys):
                result['skipped'].append((user.get('email'),
                                          'claim_lost_race'))
                continue
            send = sms_service.send_sms(
                user['phone'], ev['body'], db=db,
                user_tz=user.get('timezone'))
            status = 'sent' if send.get('sent') else 'failed'
            db.stamp_sms_moment(user['id'], local_today, status, PURPOSE)
            result['sent' if status == 'sent' else 'skipped'].append(
                (user.get('email'),
                 status if status == 'sent'
                 else f"send_failed:{send.get('skipped') or send.get('error')}"))
            print(f"[sms-moment] {status} for user ending "
                  f"...{(user.get('phone') or '')[-4:]} "
                  f"({len(ev['items'])} item(s))")
        return result
    except Exception as e:                            # noqa: BLE001
        print(f"[sms-moment] tick raised (non-fatal): {type(e).__name__}: {e}")
        result['aborted'] = 'exception'
        return result
