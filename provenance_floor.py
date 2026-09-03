"""provenance_floor.py — deterministic "prove it belongs" floor. NO AI.

Born from the 2026-08-12 Anthropic spend-cap brownout: with every model call
failing 400, the classifier failed OPEN, the parser mis-attributed junk to
real kids, and the first-digest AI review's failure was counted as "0
findings -> PASS" — so brand-new customers received a U-Haul quote, an S.F.
Chronicle salary article, a tech newsletter, and another app's "your daily
digest has arrived" email rendered as kid events.

Founder rule this module implements: every digest item must connect to a
known child, school, camp, activity/program/keyword, a watched sender, or
content the parent deliberately forwarded/texted. Anything else is
"unproven".

Pure text/regex, zero model calls, so it keeps working during exactly the
outage that created it. Deliberately does NOT trust the item's stored kid
attribution (item['child']) as proof — during the outage junk got
mis-attributed to real kids, so attribution is the corrupted signal, not the
proof (same lesson as membership_org_filter's 2026-06-07 note).

House rules, enforced by construction:
  - PROVENANCE_FLOOR_ENABLED default OFF, read at call time. OFF = shadow:
    apply_floor logs what it WOULD hide and mutates nothing (byte-identical,
    pinned in tests/test_provenance_floor.py).
  - Removal is RECOVERABLE only: db.mark_event_hidden / db.mark_action_hidden
    (reason 'unproven' -> Hidden footer, one tap back). An item with no
    persisted id, a False return, or an exception is KEPT — never a silent
    drop.
  - Fail-open: any internal error leaves parsed_data untouched.

SUNSET: retire (make the shadow log permanent telemetry or delete outright)
once the one-shot digest architecture ships with its own deterministic
admission contract; until then this is the no-AI floor under every
AI-dependent quality layer.
"""
import os
import re

# Generic tokens that alone never prove family provenance. "Summer camp for
# kids" matches half the marketing on the internet; a school NAME token
# ("johnson", "birchwood") is the distinctive part. Lowercase, matched against
# lowercased tokens.
GENERIC_TOKENS = frozenset({
    # kid/school/camp vocabulary every marketer uses
    'school', 'schools', 'preschool', 'camp', 'camps', 'class', 'classes',
    'classroom', 'kid', 'kids', 'child', 'children', 'family', 'families',
    'parent', 'parents', 'student', 'students', 'teacher', 'teachers',
    'grade', 'grades', 'summer', 'fall', 'winter', 'spring', 'day', 'days',
    'week', 'weeks', 'weekly', 'daily', 'year', 'years', 'club', 'clubs',
    'team', 'teams', 'group', 'groups', 'program', 'programs', 'activity',
    'activities', 'lesson', 'lessons', 'practice', 'session', 'sessions',
    # institution shape words (the school NAME is the distinctive token)
    'elementary', 'middle', 'high', 'academy', 'center', 'centre',
    'district', 'county', 'city', 'community', 'public', 'private',
    # generic email/digest words (the incident items are full of these)
    'digest', 'newsletter', 'email', 'update', 'updates', 'news', 'event',
    'events', 'reminder', 'notice', 'info', 'information', 'room',
    # function words that survive the len>=3 cut
    'the', 'and', 'for', 'with', 'your', 'our', 'their', 'his', 'her',
    'new', 'all', 'this', 'that', 'from', 'has', 'have', 'are', 'was',
    'not', 'you', 'about', 'time', 'today', 'tomorrow', 'morning',
    'afternoon', 'evening', 'night', 'first', 'last', 'next',
})

_WORD_RE = re.compile(r'[a-z0-9]+')

# Institutional sender TLD shapes that are proof on their own: .edu and the
# k12 state pattern (lincoln.k12.ca.us).
_EDU_DOMAIN_RE = re.compile(
    r'(?:^|\.)edu$|\.k12\.[a-z]{2}\.us$'
    # 2026-09-03 (Kristin Pinnell's first letter): Georgia districts mail from
    # cobbk12.org-style domains, not name.k12.ga.us, and the floor hid ASVAB /
    # band / picture day rows from the district's own sender. A domain label
    # carrying k12 is a school district.
    r'|(?:^|\.)[a-z0-9-]*k12[a-z0-9-]*\.'
)

# 2026-09-03: rows that are school life by their own words. The floor exists to
# stop a U-Haul quote, a salary article and a tech newsletter from rendering as
# kid events during an AI brownout; it was never meant to hide a band concert,
# picture day or the PSAT from a high-schooler's first letter, which is what it
# did to Kristin Pinnell on 2026-09-02 when her kids had no school vocabulary
# on file yet. Deliberately NOT the generic words (school, camp, kids, class),
# which marketing uses too. Founder 2026-08-29: school rows never vanish unless
# not relevant or wrong.
SCHOOL_LIFE_RE = re.compile(
    r'(?i)\b(?:'
    r'marching\s+band|band\s+(?:concert|camp|football|game|director|booster|drive|glove|uniform)|'
    r'(?:first|spring|winter|fall|holiday)\s+(?:band|choir|chorus|orchestra)\s+concert|'
    r'picture\s*(?:day|retake)|yearbook|field[\s-]?trip|permission\s+slip|'
    r'psat|sat\s+(?:registration|test|prep)|act\s+(?:registration|test)|asvab|ap\s+exam|'
    r'college\s+fair|dual\s+enrollment|financial\s+aid\s+night|fafsa|'
    r'homecoming|prom|graduation|senior\s+(?:treat|pictures|night|class)|class\s+of\s+20\d\d|'
    r'report\s+card|progress\s+report|curriculum\s+night|open\s+house|meet\s+the\s+teacher|'
    r'parent[\s-]teacher|early\s+(?:release|dismissal)|no\s+school|'
    r'schools?\s+closed|first\s+day\s+of\s+school|last\s+day\s+of\s+school|'
    r'cafeteria|lunch\s+(?:account|money|balance)|mypaymentsplus|'
    r'pta|pto|ptso|ptsa|principal|school\s+counselor|homeroom|'
    r'spirit\s+(?:day|night|week|wear)|intramurals?|tryouts?|varsity|'
    r'kindergarten|pre-?k\b|elementary\s+school|middle\s+school|high\s+school'
    r')\b'
)


# Same convention as digest_sender._is_user_submitted /
# judge_consumer._is_user_submitted: rows minted from a texted photo/note
# carry source_email_id 'sms-<MessageSid>' (sms_inbound.SMS_PREFIX), forwards
# to save@ carry 'fwd-<uuid>' (forward_in.FWD_PREFIX).
_USER_SUBMITTED_PREFIXES = ('sms-', 'fwd-')

# The parsed_data lists the digest pipeline's content passes walk, and
# whether each holds events (True) or actions (False) — same table as the
# B4 membership-org and B4.6 civic blocks in main.py.
_PARSED_KEYS = (
    ('events', True), ('coming_up', True),
    ('action_items', False), ('items_to_bring', False),
)


def floor_enabled() -> bool:
    """PROVENANCE_FLOOR_ENABLED (default OFF, read at call time so a Render
    env-var flip takes effect on the next digest run, no redeploy). ON =
    the B4.7 pipeline pass ENFORCES the floor (recoverable hides, reason
    'unproven'); OFF = shadow, log-only, byte-identical parsed_data."""
    v = (os.environ.get('PROVENANCE_FLOOR_ENABLED') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


def _distinctive_tokens(phrase):
    """Lowercased alnum tokens of a vocabulary phrase, minus GENERIC_TOKENS,
    minus anything shorter than 3 chars or purely numeric. 'Johnson
    Elementary School' -> {'johnson'}."""
    out = set()
    for tok in _WORD_RE.findall(str(phrase or '').lower()):
        if len(tok) >= 3 and tok not in GENERIC_TOKENS and not tok.isdigit():
            out.add(tok)
    return out


def _iter_phrases(value):
    """Yield string phrases from a children list-field, which can be a JSON-
    decoded list, a raw string, or (programs) a list of {'name','type'}
    dicts."""
    if isinstance(value, str):
        values = [value]
    elif isinstance(value, (list, tuple)):
        values = value
    else:
        values = []
    for v in values:
        if isinstance(v, dict):
            v = v.get('name')
        v = str(v or '').strip()
        if v:
            yield v


def build_vocabulary(children, detected_camps, watched_senders) -> dict:
    """Assemble the family's known world from the three DB surfaces.

      children        rows from db.get_user_children(user_id) — name,
                      nicknames (list), school, camp, class_identifier,
                      keywords/activities/programs (lists; programs rows are
                      {'name','type'} dicts).
      detected_camps  rows from db.get_detected_camps(user_id) — domain +
                      camp_name.
      watched_senders rows from db.get_user_watched_senders(user_id) —
                      sender_pattern (a full email or a domain, per the
                      Settings form's normalization).

    Returns {'kid_names', 'vocab_tokens', 'sender_patterns',
    'sender_domains'} — all lowercased sets. Defensive: rows of any vintage,
    never raises."""
    vocab = {
        'kid_names': set(),        # word-boundary matched, len>=3
        'vocab_tokens': set(),     # distinctive tokens (stoplist applied)
        'sender_patterns': set(),  # full-email watched patterns
        'sender_domains': set(),   # domain patterns + detected camp domains
    }
    for c in (children or []):
        if not isinstance(c, dict):
            continue
        names = [c.get('name')]
        names.extend(_iter_phrases(c.get('nicknames')))
        for n in names:
            n = str(n or '').strip().lower()
            if len(n) >= 3:
                vocab['kid_names'].add(n)
        for field in ('school', 'camp', 'class_identifier'):
            vocab['vocab_tokens'] |= _distinctive_tokens(c.get(field))
        for field in ('programs', 'activities', 'keywords'):
            for phrase in _iter_phrases(c.get(field)):
                vocab['vocab_tokens'] |= _distinctive_tokens(phrase)
    for camp in (detected_camps or []):
        if not isinstance(camp, dict):
            continue
        d = str(camp.get('domain') or '').strip().lower()
        if d:
            vocab['sender_domains'].add(d)
        vocab['vocab_tokens'] |= _distinctive_tokens(camp.get('camp_name'))
    for ws in (watched_senders or []):
        if not isinstance(ws, dict):
            continue
        p = str(ws.get('sender_pattern') or '').strip().lower().lstrip('@')
        if not p:
            continue
        if '@' in p:
            vocab['sender_patterns'].add(p)
            vocab['sender_domains'].add(p.split('@', 1)[-1])
        else:
            vocab['sender_domains'].add(p)
    return vocab


def _item_text(item) -> str:
    return ' '.join(
        str(item.get(k) or '') for k in
        ('title', 'task', 'item', 'description')
    ).strip()


def _sender_of(item) -> str:
    return str(item.get('source_sender') or item.get('sender') or '')


def _domain_of(sender) -> str:
    m = re.search(r'@([a-z0-9.\-]+)', str(sender or '').lower())
    return m.group(1).rstrip('.>') if m else ''


def _email_of(sender) -> str:
    m = re.search(r'([a-z0-9._%+\-]+@[a-z0-9.\-]+)', str(sender or '').lower())
    return m.group(1).rstrip('.>') if m else ''


def _domain_matches(domain, pattern) -> bool:
    """Exact domain or subdomain-of (mail.campbirchwood.org matches
    campbirchwood.org)."""
    return bool(domain) and (domain == pattern
                             or domain.endswith('.' + pattern))


def is_user_submitted(item) -> bool:
    """Did the parent hand us this item herself (texted photo/note or a
    forward to save@)? Prefix convention on source_email_id/gmail_id, same
    test digest_sender._is_user_submitted and judge_consumer use; a truthy
    'user_submitted' key is honored too, defensively."""
    if not isinstance(item, dict):
        return False
    if item.get('user_submitted'):
        return True
    for k in ('source_email_id', 'gmail_id'):
        v = str(item.get(k) or '')
        if v.startswith(_USER_SUBMITTED_PREFIXES):
            return True
    return False


def item_provenance(item, vocab):
    """Why this item belongs in this family's digest, or None (= unproven).

    Returns one of 'kid_name', 'family_vocabulary', 'known_sender',
    'user_submitted', 'school_life'. Pure text/regex. Deliberately IGNORES item['child'] —
    stored attribution was the corrupted signal during the brownout, so a
    kid pill alone proves nothing."""
    if not isinstance(item, dict):
        return None
    vocab = vocab or {}
    text = _item_text(item)
    tl = text.lower()
    # (a) a registered kid's name or nickname, word-boundary, in the content.
    for n in (vocab.get('kid_names') or ()):
        if len(n) >= 3 and re.search(r'\b' + re.escape(n) + r'\b', tl):
            return 'kid_name'
    # (c) the sender is a known one: watched pattern, detected camp domain,
    #     or an institutional .edu / .k12.xx.us domain. Checked BEFORE the
    #     vocabulary signal so a watched sender whose address contains a
    #     school token still reports the stronger, user-declared reason.
    sender = _sender_of(item)
    domain = _domain_of(sender)
    email = _email_of(sender)
    if email and email in (vocab.get('sender_patterns') or ()):
        return 'known_sender'
    for d in (vocab.get('sender_domains') or ()):
        if _domain_matches(domain, d):
            return 'known_sender'
    if domain and _EDU_DOMAIN_RE.search(domain):
        return 'known_sender'
    # (b) a distinctive family-vocabulary token (school/camp/program/activity/
    #     keyword name) in the content or the sender display.
    hay = _WORD_RE.findall((text + ' ' + sender).lower())
    if (vocab.get('vocab_tokens') or set()) & set(hay):
        return 'family_vocabulary'
    # (d) the parent deliberately texted/forwarded this content.
    if is_user_submitted(item):
        return 'user_submitted'
    # (e) school life by its own words (2026-09-03, see SCHOOL_LIFE_RE).
    if SCHOOL_LIFE_RE.search(text):
        return 'school_life'
    return None


def evaluate(items, vocab):
    """Pure. Partition into (kept, unproven) — same shape as
    membership_org_filter.evaluate. Non-dict rows are kept untouched (never
    our business). The caller decides shadow (log) vs enforce (hide
    recoverably)."""
    kept, unproven = [], []
    for it in (items or []):
        if isinstance(it, dict) and item_provenance(it, vocab) is None:
            unproven.append(it)
        else:
            kept.append(it)
    return kept, unproven


def _vocab_is_empty(vocab) -> bool:
    return not (vocab.get('kid_names') or vocab.get('vocab_tokens')
                or vocab.get('sender_patterns') or vocab.get('sender_domains'))


def apply_floor(db, user_id, user_email, parsed_data, enforce,
                reason='unproven') -> int:
    """Run the floor over parsed_data's four content lists.

    enforce=False (shadow): logs one '[provenance-floor] SHADOW would-hide'
    line per affected list, mutates NOTHING (byte-identical, pinned in
    tests). enforce=True: hides each unproven item RECOVERABLY via
    db.mark_event_hidden / db.mark_action_hidden (reason -> Hidden footer)
    and removes it from the in-memory list; an item with no persisted id, a
    False return, or a raised exception is KEPT. Returns the count actually
    hidden. Fail-open: any internal error logs '[provenance-floor] skipped
    (non-fatal)' and leaves parsed_data untouched."""
    hidden_total = 0
    try:
        children = detected_camps = watched = []
        try:
            children = db.get_user_children(user_id) or []
        except Exception:
            children = []
        try:
            detected_camps = db.get_detected_camps(user_id) or []
        except Exception:
            detected_camps = []
        try:
            watched = db.get_user_watched_senders(user_id) or []
        except Exception:
            watched = []
        vocab = build_vocabulary(children, detected_camps, watched)
        if _vocab_is_empty(vocab):
            # Nothing on file to prove against (no kids, no senders): the
            # floor cannot distinguish anything, and enforcing here would
            # hide EVERY item for a profile-less account. Skip entirely —
            # north star: never filter plausible kid content on no signal.
            print(f"[provenance-floor] no vocabulary on file for "
                  f"{user_email or user_id}; skipping")
            return 0
        for key, is_event in _PARSED_KEYS:
            lst = parsed_data.get(key)
            if not (isinstance(lst, list) and lst):
                continue
            kept, unproven = evaluate(lst, vocab)
            if not unproven:
                continue
            titles = '; '.join(
                str(x.get('title') or x.get('task') or x.get('item') or '')[:60]
                for x in unproven)
            print(f"[provenance-floor] "
                  f"{'HIDE' if enforce else 'SHADOW would-hide'} "
                  f"{len(unproven)} {key} for {user_email or user_id}: "
                  f"{titles}")
            if not enforce:
                continue  # shadow: log only, drop nothing
            for it in unproven:
                pid = (it.get('event_id') or it.get('_action_id')
                       or it.get('item_id') or '')
                if not pid:
                    kept.append(it)  # no id → can't recover → keep
                    continue
                try:
                    ok = (db.mark_event_hidden(user_id, pid, reason)
                          if is_event
                          else db.mark_action_hidden(user_id, pid, reason))
                    # False = stale id, or a row the parent already
                    # RECOVERED from the footer. Either way we can't make
                    # this recoverable, so we never drop it.
                    if not ok:
                        kept.append(it)
                    else:
                        hidden_total += 1
                except Exception as h:
                    kept.append(it)  # mark failed → keep, never lose
                    print(f"[provenance-floor] mark_hidden failed {pid}: {h}")
            parsed_data[key] = kept
    except Exception as e:
        print(f"[provenance-floor] skipped (non-fatal): {e}")
    return hidden_total
