"""Keep one family's to-dos current with later mail from that same family.

A to-do taken from an earlier email stays wrong when a later email in the
same thread, or about the same thing, confirms it, receipts it, or changes
a detail (a newer ticket price replaces the older one). The writer also
turns "call if you would like" into "Call the school" and "pink" into
"any". This pass fixes those from the emails already in this letter.

Nothing here is remembered between families. A to-do is only compared with
emails that belong to its own mailbox. There is no cache.

Builds do not write. ``commit_stored`` runs only after a letter is saved,
and only for rows that belong to that same account.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

_PRICE_RE = re.compile(r'\$\d{1,4}(?:\.\d{2})?(?!\d)')
_SENTENCE_RE = re.compile(r'(?<=[.!?])\s+|\n+')
_REPLY_PREFIX_RE = re.compile(
    r'^(?:(?:re|fw|fwd)\s*:\s*)+', re.IGNORECASE)
_OPTIONAL_RE = re.compile(
    r"\b(?:only if|if you would like|if you'd like|if you wish|optional)\b",
    re.IGNORECASE)
_KEEP_CONDITIONAL_RE = re.compile(
    r"\bif you have not\b|\bif you haven't\b|\bunless you (?:have )?already\b",
    re.IGNORECASE)
_COLOR_RE = re.compile(
    r'\b(pink|blue|red|green|yellow|orange|purple|black|white|navy|gold|'
    r'silver|teal|gray|grey)\b',
    re.IGNORECASE)
_MUST_RE = re.compile(r'\bmust\b(.{0,80})', re.IGNORECASE)
_VERB_RE = re.compile(
    r'\b(register|sign|rsvp|reply|respond|pay|submit|complete|fill|book|'
    r'reserve|enrol\w*|bring|wear|pack|return|buy|order|call|contact|'
    r'phone|email|reach|discuss)\b',
    re.IGNORECASE)
_COURTESY_RE = re.compile(
    r'\b(?:call|contact|phone|email|reach|discuss)\b', re.IGNORECASE)
_NEVER_CLOSE_RE = re.compile(
    r'\b(?:bring|wear|pack|return|buy|purchase|pick\s+up|drop\s+off|'
    r'order|practice|read)\b',
    re.IGNORECASE)
_ASK_RE = {
    'pay': re.compile(r'\b(?:pay|payment|paid)\b', re.IGNORECASE),
    'rsvp': re.compile(r'\b(?:rsvp|r\.s\.v\.p\.?|reply|respond)\b', re.IGNORECASE),
    'register': re.compile(
        r'\b(?:register|registration|enrol\w*)\b', re.IGNORECASE),
    # A deadline signup ("sign up by Friday") is not the same ask as a
    # session registration. A bare "registration confirmed" must not
    # close the festival signup.
    'signup': re.compile(r'\b(?:sign[\s-]?up|signup)\b', re.IGNORECASE),
    'submit': re.compile(
        r'\b(?:submit|submission|fill\s+out|complete\s+(?:the\s+)?form)\b',
        re.IGNORECASE),
    'book': re.compile(r'\b(?:book|reserve|reservation)\b', re.IGNORECASE),
}
_RECEIPT_RE = {
    'pay': re.compile(
        r'\b(?:payment\s+(?:has\s+been\s+)?(?:received|confirmed)|'
        r'receipt\s+for\s+your\s+payment|payment\s+receipt|'
        r'thank\s+you\s+for\s+your\s+payment)\b',
        re.IGNORECASE),
    'rsvp': re.compile(
        r"\b(?:thanks?(?:\s+you)?\s+for\s+(?:your\s+)?(?:rsvp|responding|"
        r"replying)|you\s+replied\s+(?:yes|no)|your\s+rsvp\s+(?:has\s+been\s+)?"
        r"(?:received|confirmed)|rsvp\s+confirm(?:ed|ation))\b",
        re.IGNORECASE),
    'register': re.compile(
        r'\b(?:registration\s+(?:has\s+been\s+|is\s+|was\s+)?confirmed|'
        r'registration\s+confirm(?:ed|ation)|you(?:\'ve|\s+have|\s+are)\s+'
        r'(?:successfully\s+)?(?:registered|enrolled)|'
        r'(?:successfully|now)\s+(?:registered|enrolled)|'
        r'thanks?(?:\s+you)?\s+for\s+(?:registering|your\s+registration|'
        r'enrolling))\b',
        re.IGNORECASE),
    'signup': re.compile(
        r"\b(?:you(?:'ve|\s+have|\s+are)\s+(?:successfully\s+)?signed\s+up|"
        r'(?:successfully|now)\s+signed\s+up|'
        r'thanks?(?:\s+you)?\s+for\s+signing\s+up|'
        r'sign[\s-]?up\s+confirm(?:ed|ation))\b',
        re.IGNORECASE),
    'submit': re.compile(
        r'\b(?:(?:form|submission)\s+(?:has\s+been\s+)?(?:received|submitted)|'
        r'thanks?(?:\s+you)?\s+for\s+(?:your\s+)?(?:submission|submitting)|'
        r'your\s+response\s+has\s+been\s+recorded)\b',
        re.IGNORECASE),
    'book': re.compile(
        r'\b(?:reservation\s+confirm(?:ed|ation)|booking\s+confirm(?:ed|ation)|'
        r'you(?:\'re|\s+are)\s+booked)\b',
        re.IGNORECASE),
}
_NOT_A_RECEIPT_RE = re.compile(
    r'\?|\b(?:if|once|after|when|unless|whether|make\s+sure|ensure|'
    r'have\s+you|did\s+you|not\s+yet|waitlist|pending|incomplete|'
    r'action\s+required|still\s+need|please|must|deadline)\b',
    re.IGNORECASE)
_GENERIC_CHILD = frozenset({'', 'family', 'unknown', 'both', 'all'})
_STOP = frozenset('''
a an the and or of to for in on at by from with your you we our
please kindly dear hello hi thanks thank this that these those it its
been being have has had will just also still only into over than then
email emails school class session program kids kid child children
family families parents parent today tomorrow tonight week monday
tuesday wednesday thursday friday saturday sunday january february
march april may june july august september october november december
register registration registering registered signup sign signing signed
rsvp reply respond pay payment paid submit book reserve booking booked
enroll enrolment enrolled enrolling confirmed confirmation
received successfully tickets ticket adults adult students student
updated update now new price prices are is was be
'''.split())
# Words that trail an activity name and are not the activity itself.
# "session" and "concert" are not in here: a newsletter that only shares
# the school name does not name the activity.
_NOT_THE_ACTIVITY = frozenset('''
a an the and or of to for in on at by from with your you we our
please kindly dear hello hi thanks thank this that these those it its
been being have has had will just also still only into over than then
today tomorrow tonight week monday tuesday wednesday thursday friday
saturday sunday january february march april may june july august
september october november december
register registration registering registered signup sign signing signed
rsvp reply respond pay payment paid submit book reserve booking booked
'''.split())


def apply(parsed, emails, children=None):
    """Return a copy of the letter with current, word-for-word to-dos.

    The input is left unchanged. Hidden rows are left unchanged. Events
    are left unchanged.
    """
    parsed = dict(parsed or {})
    emails = [e for e in (emails or []) if isinstance(e, dict)]
    children = list(children or [])
    closed = list(parsed.get('_currency_closed') or [])
    details = list(parsed.get('_currency_closed_details') or [])
    actions = []
    for raw in parsed.get('action_items') or []:
        if not isinstance(raw, dict):
            actions.append(raw)
            continue
        if raw.get('_check_hidden'):
            actions.append(dict(raw))
            continue
        row = dict(raw)
        scoped = _emails_for(row, emails)
        sentence = _source_sentence(row, scoped, children)
        if sentence and _is_optional(sentence):
            phrase = _optional_phrase(sentence)
            task = str(row.get('task') or '')
            if phrase and phrase.lower() in task.lower():
                row['optional'] = True
            elif _is_courtesy(task) or not _shares_a_concrete_ask(task, sentence):
                _note_closed(closed, details, row)
                continue
            else:
                row['task'] = _clean(sentence)
                row['description'] = ''
                row['optional'] = True
                if _known_ids(row):
                    row['_currency_task_updated'] = True
        elif sentence:
            restored = _restore_requirement(row.get('task') or '', sentence)
            if restored and restored != (row.get('task') or ''):
                row['task'] = restored
                row['description'] = ''
                if _known_ids(row):
                    row['_currency_task_updated'] = True
        _refresh_prices(row, scoped)
        actions.append(row)

    still = []
    for row in actions:
        if not isinstance(row, dict):
            still.append(row)
            continue
        scoped = _emails_for(row, emails)
        same_family = _same_family(row, actions)
        if _closed_by_later_mail(row, same_family, scoped, children):
            _note_closed(closed, details, row)
            continue
        remaining = _remaining_task(row, scoped, children)
        if remaining and remaining != (row.get('task') or ''):
            row['task'] = remaining
            row['description'] = ''
            if _known_ids(row):
                row['_currency_task_updated'] = True
        still.append(row)
    parsed['action_items'] = still
    parsed['_currency_closed'] = list(dict.fromkeys(closed))
    parsed['_currency_closed_details'] = _dedupe_details(details)
    return parsed


def grade(parsed, emails, children=None):
    """Name the to-dos that are still wrong. Empty means the letter is current."""
    parsed = parsed or {}
    emails = [e for e in (emails or []) if isinstance(e, dict)]
    children = list(children or [])
    findings = []
    rows = [r for r in (parsed.get('action_items') or [])
            if isinstance(r, dict) and not r.get('_check_hidden')]
    for row in rows:
        scoped = _emails_for(row, emails)
        task = str(row.get('task') or '')
        sentence = _source_sentence(row, scoped, children)
        if sentence and _is_optional(sentence):
            phrase = _optional_phrase(sentence)
            if not (phrase and phrase.lower() in task.lower()):
                findings.append({
                    'kind': 'optional_ask',
                    'task': task,
                    'detail': _clean(sentence),
                })
        if sentence:
            missing = _missing_requirement(task, sentence)
            if missing:
                findings.append({
                    'kind': 'requirement_dropped',
                    'task': task,
                    'detail': missing,
                })
        stale = _stale_prices(row, scoped)
        if stale:
            findings.append({
                'kind': 'stale_detail',
                'task': task,
                'detail': stale,
            })
        if _closed_by_later_mail(row, _same_family(row, rows), scoped, children):
            findings.append({
                'kind': 'already_done',
                'task': task,
                'detail': 'a later email confirms it',
            })
    return findings


def replay(cases):
    """Count wrong to-dos before and after, one family at a time.

    ``cases`` is a list of ``{parsed, emails, children}``. Nothing is
    kept after a case finishes.
    """
    before = 0
    after = 0
    letters = []
    for case in cases or []:
        parsed = case.get('parsed') or {}
        emails = case.get('emails') or []
        children = case.get('children')
        before += len(grade(parsed, emails, children))
        fixed = apply(parsed, emails, children)
        after += len(grade(fixed, emails, children))
        letters.append(fixed)
    return {'before': before, 'after': after, 'letters': letters}


def commit_stored(db, user_id, parsed):
    """After a letter is saved, close or rewrite only this account's rows.

    A missing owner check skips the row. A build that is not saved must
    not call this.
    """
    if db is None or not user_id or not isinstance(parsed, dict):
        return {'closed': [], 'rewritten': []}
    user_id = str(user_id)
    closed, rewritten = [], []
    for item_id in parsed.get('_currency_closed') or []:
        if _close_if_owner(db, user_id, item_id):
            closed.append(str(item_id))
    _close_matching_open_items(db, user_id, parsed, closed)
    for row in parsed.get('action_items') or []:
        if not isinstance(row, dict) or not row.get('_currency_task_updated'):
            continue
        task = str(row.get('task') or '').strip()
        if not task:
            continue
        for item_id in _known_ids(row):
            if _rewrite_if_owner(db, user_id, item_id, task):
                rewritten.append(item_id)
    return {'closed': closed, 'rewritten': rewritten}


def _known_ids(row):
    """Ids this letter already trusts for this to-do. Claims are not ids."""
    if not isinstance(row, dict):
        return []
    found = []
    for key in ('item_id', '_action_id', '_state_item_id',
                '_stored_control_id'):
        val = str(row.get(key) or '').strip()
        if val and val not in found:
            found.append(val)
    return found


def _note_closed(closed, details, row):
    for item_id in _known_ids(row):
        closed.append(item_id)
    details.append({
        'ids': _known_ids(row),
        'task': str(row.get('task') or ''),
        'source_email_id': _row_source_id(row),
        'child': str(row.get('child') or row.get('child_name') or ''),
    })


def _row_source_id(row):
    """A source id already on the row. A model's unproven claim is not one."""
    for key in ('source_email_id', 'gmail_id', 'source_gmail_id'):
        val = str(row.get(key) or '').strip()
        if val:
            return val
    return ''


def _dedupe_details(details):
    seen = set()
    kept = []
    for detail in details:
        if not isinstance(detail, dict):
            continue
        key = (tuple(detail.get('ids') or []),
               detail.get('task') or '',
               detail.get('source_email_id') or '')
        if key in seen:
            continue
        seen.add(key)
        kept.append(detail)
    return kept


def _close_matching_open_items(db, user_id, parsed, closed):
    """Close this account's saved copy of a to-do the letter just dropped.

    The writer often copies the saved id onto ``_state_item_id`` and
    leaves ``item_id`` empty. A saved row with no id on the letter is
    closed only when it is the one open ask with the same words. Another
    account's rows are never read.
    """
    details = [d for d in (parsed.get('_currency_closed_details') or [])
               if isinstance(d, dict)]
    if not details or not hasattr(db, 'get_open_action_items'):
        return
    try:
        open_rows = list(db.get_open_action_items(user_id) or [])
    except Exception:
        return
    already = set(closed)
    for detail in details:
        matches = []
        for stored in open_rows:
            if not isinstance(stored, dict):
                continue
            item_id = str(stored.get('item_id') or stored.get('id') or
                          '').strip()
            if not item_id or item_id in already:
                continue
            if not _stored_same_ask(detail, stored):
                continue
            matches.append(item_id)
        if len(matches) != 1:
            continue
        if _close_if_owner(db, user_id, matches[0]):
            closed.append(matches[0])
            already.add(matches[0])


def _stored_same_ask(detail, stored):
    stored_id = str(stored.get('item_id') or stored.get('id') or '').strip()
    if stored_id and stored_id in (detail.get('ids') or []):
        return True
    stored_task = str(stored.get('task') or '')
    task = str(detail.get('task') or '')
    if not stored_task or not task or _tasks_conflict(task, stored_task):
        return False
    source = str(detail.get('source_email_id') or '')
    stored_source = str(stored.get('source_email_id') or
                        stored.get('gmail_id') or '').strip()
    if source and stored_source and source == stored_source:
        return _child_compatible(detail.get('child'), stored)
    kind = _ask_kind(task)
    if not kind or _ask_kind(stored_task) != kind:
        return False
    if not _child_compatible(detail.get('child'), stored):
        return False
    # A saved to-do that names an extra thing stays open. "Wake Forest
    # and the spring concert" is not finished because Wake Forest is.
    extra = {token for token in _tokens(stored_task) - _tokens(task)
             if len(token) >= 5}
    if extra:
        return False
    if _norm_task(task) == _norm_task(stored_task):
        return True
    return len(_tokens(task) & _tokens(stored_task)) >= 2


def _tasks_conflict(left, right):
    """Both sides name a thing the other does not. Extra detail is fine."""
    left_tokens = _tokens(left)
    right_tokens = _tokens(right)
    left_only = {token for token in left_tokens - right_tokens if len(token) >= 5}
    right_only = {token for token in right_tokens - left_tokens if len(token) >= 5}
    return bool(left_only and right_only)


def _child_compatible(child, stored):
    left = str(child or '').strip()
    right = str(stored.get('child_name') or stored.get('child') or '').strip()
    if left.lower() in _GENERIC_CHILD or right.lower() in _GENERIC_CHILD:
        return True
    return left.split()[0].lower() == right.split()[0].lower()


def _norm_task(text):
    return re.sub(r'[^a-z0-9]+', ' ', str(text or '').lower()).strip()


def _close_if_owner(db, user_id, item_id):
    item_id = str(item_id or '').strip()
    if not item_id:
        return False
    try:
        stored = db.get_action_item(item_id)
    except Exception:
        return False
    if not stored or str(stored.get('user_id') or '') != user_id:
        return False
    try:
        db.mark_action_done(item_id)
    except Exception:
        return False
    return True


def _rewrite_if_owner(db, user_id, item_id, task):
    try:
        stored = db.get_action_item(item_id)
    except Exception:
        return False
    if not stored or str(stored.get('user_id') or '') != user_id:
        return False
    try:
        return bool(db.update_action_item_task(user_id, item_id, task))
    except Exception:
        return False


def _same_family(row, rows):
    box = _mailbox(row)
    if not box:
        return [other for other in rows if not _mailbox(other)]
    return [other for other in rows if _mailbox(other) in ('', box)]


def _emails_for(row, emails):
    """Emails this to-do may read. Another mailbox is never included."""
    row_box = _mailbox(row)
    labeled = {}
    unlabeled = []
    for email in emails or []:
        box = _mailbox(email)
        if box:
            labeled.setdefault(box, []).append(email)
        else:
            unlabeled.append(email)
    if row_box:
        own = list(labeled.get(row_box) or [])
        if len(labeled) <= 1:
            own.extend(unlabeled)
        return own
    if len(labeled) > 1:
        return unlabeled
    if len(labeled) == 1:
        return unlabeled + next(iter(labeled.values()))
    return list(emails or [])


def _mailbox(obj):
    if not isinstance(obj, dict):
        return ''
    return str(obj.get('source_mailbox_user_id') or obj.get('mailbox_user_id')
               or '').strip()


def _is_optional(text):
    if _KEEP_CONDITIONAL_RE.search(text or ''):
        return False
    return bool(_OPTIONAL_RE.search(text or ''))


def _optional_phrase(text):
    match = _OPTIONAL_RE.search(text or '')
    return match.group(0) if match else ''


def _is_courtesy(task):
    return bool(_COURTESY_RE.search(task or '')) and not _NEVER_CLOSE_RE.search(
        task or '')


def _shares_a_concrete_ask(task, sentence):
    """A wear, bring, pay, or register ask is concrete. A bare call is not."""
    if _NEVER_CLOSE_RE.search(task or '') or _ASK_RE['pay'].search(task or ''):
        return True
    if (_ASK_RE['register'].search(task or '')
            or _ASK_RE['signup'].search(task or '')
            or _ASK_RE['submit'].search(task or '')):
        return True
    return False


def _restore_requirement(task, sentence):
    missing = _missing_requirement(task, sentence)
    if not missing:
        return task
    return _clean(sentence)


def _missing_requirement(task, sentence):
    """A color or a must-clause the task dropped. Empty if the task kept it."""
    blob = (task or '').lower()
    for color in _COLOR_RE.findall(sentence or ''):
        if color.lower() not in blob:
            return color.lower()
    clause = _MUST_RE.search(sentence or '')
    if not clause:
        return ''
    missing = []
    for token in _tokens(clause.group(0)):
        if token not in _tokens(task):
            missing.append(token)
    if not missing:
        return ''
    # "must" alone is not a dropped fact. A real word from the clause is.
    words = [token for token in missing if token != 'must']
    return ' '.join(words or missing)


_CATEGORY_RE = re.compile(
    r'\b(adults?|students?|kids?|children|child)\b', re.IGNORECASE)
# A price belongs to the words in its own clause. The next clause's
# label must not steal it ("Adults: $12; students: $5").
_CLAUSE_BOUNDARY_RE = re.compile(r'[,;]|\n+|\band\b', re.IGNORECASE)
_PASSAGE_RE = re.compile(r'(?<=[.!?;])\s+|\n+')
_STEP_CONNECTOR_RE = re.compile(
    r'(?:[\s,;]*)(?:\b(?:and|then)\b[\s,;]*)+$', re.IGNORECASE)


def _refresh_prices(row, emails):
    changes = _price_changes(row, emails)
    if not changes:
        return
    changed = False
    for key in ('task', 'description'):
        updated = _replace_categorized_prices(row.get(key) or '', changes)
        if updated != (row.get(key) or ''):
            row[key] = updated
            changed = True
    if changed and _known_ids(row):
        row['_currency_task_updated'] = True


def _stale_prices(row, emails):
    changes = _price_changes(row, emails)
    if not changes:
        return ''
    blob = f"{row.get('task') or ''} {row.get('description') or ''}"
    stale = []
    for match in _PRICE_RE.finditer(blob):
        cat = _category_near(blob, match.start(), match.end())
        if cat in changes and match.group(0) != changes[cat]:
            stale.append(match.group(0))
    return ' '.join(stale)


def _price_changes(row, emails):
    """Newest price for each named group, from this activity's own passage.

    A price with no named group is left alone. Position in the sentence
    is not a match: adults stay adults even when the later email lists
    students first. A price sitting next to a mention of this activity,
    in a passage about something else, is not this activity's price.
    """
    dated = []
    for email, cats in _related_emails(row, emails):
        if cats:
            dated.append((email, cats))
    if len(dated) < 2:
        return {}
    dated.sort(key=lambda item: _when(item[0]) or datetime.min.replace(
        tzinfo=timezone.utc))
    changes = {}
    categories = set()
    for _email, cats in dated:
        categories.update(cats)
    for cat in categories:
        mentions = [cats[cat] for _email, cats in dated if cat in cats]
        if len(mentions) < 2 or mentions[0] == mentions[-1]:
            continue
        changes[cat] = mentions[-1]
    return changes


def _prices_by_category(text):
    found = {}
    for match in _PRICE_RE.finditer(text or ''):
        cat = _category_near(text, match.start(), match.end())
        if cat and cat not in found:
            found[cat] = match.group(0)
    return found


def _category_near(text, start, end):
    """The group named in the same clause as this amount.

    "Adults: $12; students: $5" keeps $12 with adults. The label after
    the semicolon is a different clause.
    """
    clause_start, clause_end = _clause_bounds(text or '', start, end)
    found = []
    for cat in _CATEGORY_RE.finditer(text or ''):
        if cat.end() <= clause_start or cat.start() >= clause_end:
            continue
        found.append(cat)
    if not found:
        return ''
    keys = {_category_key(cat.group(1)) for cat in found}
    keys.discard('')
    if len(keys) == 1:
        return next(iter(keys))
    best = ''
    best_dist = None
    best_before = False
    for cat in found:
        before = cat.end() <= start
        if before:
            dist = start - cat.end()
        elif cat.start() >= end:
            dist = cat.start() - end
        else:
            dist = 0
            before = True
        if (best_dist is None or dist < best_dist
                or (dist == best_dist and before and not best_before)):
            best_dist = dist
            best_before = before
            best = cat.group(1)
    return _category_key(best)


def _clause_bounds(text, start, end):
    """Start and end of the clause that holds the price at [start, end)."""
    left = 0
    right = len(text)
    for match in _CLAUSE_BOUNDARY_RE.finditer(text):
        if match.start() <= start:
            left = match.end()
        elif match.start() >= end and match.start() < right:
            right = match.start()
    return left, right


def _category_key(word):
    word = (word or '').lower()
    if word.startswith('adult'):
        return 'adult'
    if word.startswith('student'):
        return 'student'
    if word in ('kid', 'kids', 'child', 'children'):
        return 'child'
    return ''


def _replace_categorized_prices(text, changes):
    if not text or not changes:
        return text
    parts = []
    last = 0
    for match in _PRICE_RE.finditer(text):
        parts.append(text[last:match.start()])
        cat = _category_near(text, match.start(), match.end())
        new = changes.get(cat)
        parts.append(new if new and new != match.group(0) else match.group(0))
        last = match.end()
    parts.append(text[last:])
    return ''.join(parts)


def _related_emails(row, emails):
    """(email, prices) from passages about this activity.

    Mentioning the activity in one sentence does not import prices from
    the next sentence. A shared subject is not enough.
    """
    found = []
    seen = set()
    for email in emails or []:
        if not isinstance(email, dict):
            continue
        key = id(email)
        if key in seen:
            continue
        cats = _activity_prices(row, email)
        if not cats:
            continue
        seen.add(key)
        found.append((email, cats))
    return found


def _activity_prices(row, email):
    """Prices in passages about this activity, not the rest of the email."""
    activity = _activity_tokens(row)
    if not activity or not isinstance(email, dict):
        return {}
    subject = str(email.get('subject') or '')
    subject_names = _about_activity(subject, activity)
    found = {}
    for passage in _body_passages(email):
        named = _about_activity(passage, activity)
        borrowed = subject_names and not named and not _other_topic(
            passage, activity)
        if not named and not borrowed:
            continue
        cats = _prices_from_passage(passage, activity, borrowed)
        for cat, price in cats.items():
            if cat not in found:
                found[cat] = price
    return found


def _prices_from_passage(passage, activity, borrowed):
    """Prices whose own clause is about this activity.

    "tickets are $15 for adults and $7 for students" keeps both amounts.
    "rehearsal is Thursday and the field trip is $20" keeps neither of
    the field-trip amounts.
    """
    if borrowed:
        return _prices_by_category(passage)
    kept = []
    carrying = False
    for clause in _price_clauses(passage):
        if _about_activity(clause, activity):
            carrying = True
            kept.append(clause)
            continue
        if carrying and not _other_topic(clause, activity):
            kept.append(clause)
            continue
        carrying = False
    if not kept:
        return {}
    return _prices_by_category('\n'.join(kept))


def _price_clauses(text):
    parts = _CLAUSE_BOUNDARY_RE.split(text or '')
    return [part for part in (_clean(part) for part in parts) if part]


def _body_passages(email):
    """Sentences and semicolon-separated parts of the body."""
    body = ''
    if isinstance(email, dict):
        body = email.get('body') or email.get('snippet') or ''
    parts = _PASSAGE_RE.split(body or '')
    return [part for part in (_clean(part) for part in parts) if part]


def _about_activity(text, activity):
    """The passage names this activity, including its own noun.

    "Wake Forest" is not enough for the Wake Forest concert. The concert
    has to be named, and a field trip is a different activity.
    """
    if not activity or not text:
        return False
    return set(activity) <= _tokens(text)


def _other_topic(text, activity, ignore=()):
    """The passage names something this activity does not.

    The row's own child is not a different activity.
    """
    skip = set(activity or ()) | set(ignore or ())
    extra = set()
    for token in _tokens(text):
        token = re.sub(r"'s$", '', token)
        if len(token) < 4 or token in _STOP or token in skip:
            continue
        extra.add(token)
    return bool(extra)


def _row_child_tokens(row):
    """This to-do's own child. A sibling's name is not included."""
    if not isinstance(row, dict):
        return set()
    tokens = set()
    for key in ('child', 'child_name'):
        name = str(row.get(key) or '').strip()
        if not name or name.lower() in _GENERIC_CHILD:
            continue
        for part in re.findall(r"[a-z']+", name.lower()):
            part = part.strip("'")
            if len(part) >= 4 and part not in _STOP:
                tokens.add(part)
    return tokens


def _closed_by_later_mail(row, rows, emails, children):
    """True only when every required step is confirmed.

    A step we cannot confirm (bring, wear, return) keeps the row, and so
    does a payment that has not been confirmed. One finished step does
    not finish the others.
    """
    del rows  # the other rows are not evidence about this one
    steps = _ask_steps(str((row or {}).get('task') or ''))
    if not steps:
        return False
    return all(_step_done(step, row, emails, children) for step in steps)


def _remaining_task(row, emails, children):
    """Drop finished steps and keep the ones still open."""
    task = str((row or {}).get('task') or '')
    steps = _ask_steps(task)
    if len(steps) < 2:
        return task
    kept = []
    changed = False
    for step in steps:
        if (step in _closable_steps(row)
                and _step_done(step, row, emails, children)):
            changed = True
            continue
        kept.append(step)
    if not changed or not kept:
        return task
    return ' and '.join(kept)


def _closable_steps(row):
    task = str((row or {}).get('task') or '')
    if not task:
        return []
    steps = []
    for step in _ask_steps(task):
        if _NEVER_CLOSE_RE.search(step):
            continue
        if not _ask_kinds(step):
            continue
        steps.append(step)
    return steps


def _ask_steps(task):
    """One piece per required action, including "then pay"."""
    spans = _ask_spans(task)
    if len(spans) <= 1:
        return [task] if task else []
    steps = []
    for index, (start, _end, _kind) in enumerate(spans):
        stop = spans[index + 1][0] if index + 1 < len(spans) else len(task)
        begin = 0 if index == 0 else start
        piece = _STEP_CONNECTOR_RE.sub('', task[begin:stop]).strip(' ,;')
        if piece:
            steps.append(piece)
    return steps or ([task] if task else [])


def _ask_spans(text):
    """Every required action. A call is its own step, not part of register."""
    found = []
    for kind, pattern in _ASK_RE.items():
        for match in pattern.finditer(text or ''):
            found.append((match.start(), match.end(), kind))
    for match in _VERB_RE.finditer(text or ''):
        found.append((match.start(), match.end(), 'keep'))
    for match in _NEVER_CLOSE_RE.finditer(text or ''):
        found.append((match.start(), match.end(), 'keep'))
    # The longer phrase wins, so "sign up" is not split into "sign".
    found.sort(key=lambda item: (item[0], item[0] - item[1]))
    spans = []
    last_end = -1
    for start, end, kind in found:
        if start < last_end:
            continue
        spans.append((start, end, kind))
        last_end = end
    return spans


def _step_done(step, row, emails, children):
    """Every closable action in this step is confirmed.

    A receipt can close register, pay, rsvp, submit, or book. Any other
    verb (call, email, bring, sign) keeps the step.
    """
    if _open_verb(step):
        return False
    kinds = _ask_kinds(step)
    if not kinds:
        return False
    return all(_kind_confirmed(kind, step, row, emails, children)
               for kind in kinds)


def _open_verb(step):
    """A verb in this step that a confirmation is not allowed to finish."""
    for match in _VERB_RE.finditer(step or ''):
        word = match.group(1).lower()
        if word in ('register', 'pay', 'rsvp', 'reply', 'respond', 'submit',
                    'book', 'reserve') or word.startswith('enrol'):
            continue
        if word == 'sign' and re.search(r'\bsign[\s-]?up\b', step or '', re.I):
            continue
        if word in ('fill', 'complete') and _ASK_RE['submit'].search(step or ''):
            continue
        return True
    return bool(_NEVER_CLOSE_RE.search(step or ''))


def _kind_confirmed(kind, step, row, emails, children):
    step_row = dict(row)
    step_row['task'] = step
    # The pay half of "register, then pay" still has to be THIS activity.
    step_row['_activity_task'] = row.get('task') or step
    source = _source_email(row, emails)
    for email in emails or []:
        if source is not None and email is source:
            continue
        if not _is_later(email, source, row):
            continue
        for receipt_kind in _receipt_kinds(kind):
            sentence = _receipt_sentence(email, receipt_kind)
            if not sentence:
                continue
            if not _child_ok(row, sentence, children):
                continue
            if _conflicts(step_row, source, sentence, email):
                continue
            if _same_thing(step_row, source, email, sentence):
                return True
    return False


def _receipt_kinds(kind):
    if kind in ('register', 'signup'):
        return (kind, 'signup' if kind == 'register' else 'register')
    return (kind,)


def _receipt_sentence(email, kind):
    pattern = _RECEIPT_RE.get(kind)
    if pattern is None:
        return ''
    for sentence in _sentences(_email_text(email)):
        if not pattern.search(sentence):
            continue
        if _NOT_A_RECEIPT_RE.search(sentence):
            continue
        return sentence
    return ''


def _ask_kinds(text):
    """Every kind of ask in the text, in the order the words appear."""
    found = []
    for kind, pattern in _ASK_RE.items():
        match = pattern.search(text or '')
        if match:
            found.append((match.start(), kind))
    found.sort()
    kinds = []
    for _start, kind in found:
        if kind not in kinds:
            kinds.append(kind)
    return kinds


def _ask_kind(text):
    """The kind of ask, from the first ask-word in the text."""
    kinds = _ask_kinds(text)
    return kinds[0] if kinds else ''


def _same_thing(row, source, email, sentence):
    """This passage is about the activity.

    The confirmation's own words have to name it. Another sentence in
    the same email does not. A thread counts only when its subject
    already names the activity and the confirmation does not name a
    different one.
    """
    activity = _activity_tokens(row)
    if _about_activity(sentence, activity):
        return True
    if _other_topic(sentence, activity, _row_child_tokens(row)):
        return False
    return _activity_thread(source, email, row)


def _activity_tokens(row):
    text = ''
    if isinstance(row, dict):
        text = row.get('_activity_task') or row.get('task') or ''
    return _tokens(text)


def _activity_phrase(row):
    """The activity being asked, without a later "then call" step."""
    text = ''
    if isinstance(row, dict):
        text = row.get('_activity_task') or row.get('task') or ''
    text = str(text)
    steps = _ask_steps(text)
    return steps[0] if steps else text


def _activity_noun(phrase, skip=()):
    """The activity's own name, such as concert or session.

    School words can sit in front of it. They are not a substitute.
    The row's own child is not the activity either.
    """
    ignored = set(skip or ())
    words = re.findall(r"[a-z0-9']+", str(phrase or '').lower())
    for word in reversed(words):
        word = re.sub(r"'s$", '', word.strip("'"))
        if word in ignored:
            continue
        if len(word) >= 4 and word not in _NOT_THE_ACTIVITY:
            return word
    return ''


def _subject_words(subject):
    text = _REPLY_PREFIX_RE.sub('', str(subject or ''))
    return {word.strip("'") for word in re.findall(r"[a-z0-9']+", text.lower())}


def _activity_thread(source, email, row):
    """A reply on a thread whose subject names this activity.

    "Wake Forest" on a newsletter is the school, not the concert. The
    subject has to name the activity itself. The child's own name does
    not have to be in the subject.
    """
    if source is None:
        return False
    if not _thread(source) or _thread(source) != _thread(email):
        return False
    phrase = _activity_phrase(row)
    child = _row_child_tokens(row)
    noun = _activity_noun(phrase, child)
    if not noun or noun not in _subject_words(source.get('subject')):
        return False
    named = set()
    for token in _tokens(phrase):
        token = re.sub(r"'s$", '', token)
        if token in child:
            continue
        named.add(token)
    return not named or named <= _tokens(source.get('subject'))


def _conflicts(row, source, sentence, email):
    """The receipt names a different thing than this to-do.

    This row's own child is not a different thing, even when her name
    is only in the confirmation. Another child, or another activity, is.
    """
    known = _tokens(row.get('task'))
    if source is not None:
        known |= _tokens(_email_text(source))
    known |= _row_child_tokens(row)
    extra = set()
    for token in _tokens(sentence) | _tokens(email.get('subject')):
        token = re.sub(r"'s$", '', token)
        if len(token) >= 5 and token not in known:
            extra.add(token)
    return bool(extra)


def _child_ok(row, sentence, children):
    named = _named_children(sentence, children, row)
    if not named:
        return True
    child = str(row.get('child') or row.get('child_name') or '').strip()
    if child.lower() in _GENERIC_CHILD:
        return True
    first = child.split()[0].lower()
    return any(name.split()[0].lower() == first for name in named)


def _named_children(text, children, row):
    blob = (text or '').lower()
    found = []
    seen = set()
    names = []
    for child in children or []:
        if isinstance(child, dict):
            names.append(child.get('name') or '')
        else:
            names.append(str(child or ''))
    own = str(row.get('child') or row.get('child_name') or '').strip()
    if own and own.lower() not in _GENERIC_CHILD:
        names.append(own)
    for name in names:
        first = str(name).strip().split()[:1]
        if not first:
            continue
        token = first[0]
        if len(token) < 2 or token.lower() in seen:
            continue
        if re.search(r'\b' + re.escape(token) + r'\b', blob, re.IGNORECASE):
            seen.add(token.lower())
            found.append(token)
    return found


def _is_later(email, source, row):
    if source is not None:
        if _email_id(email) and _email_id(email) == _email_id(source):
            return False
        left = _when(email)
        right = _when(source)
        if left and right:
            return left > right
        return True
    source_id = str(row.get('source_email_id') or row.get('gmail_id') or
                    row.get('source_gmail_id') or '').strip()
    if source_id and _email_id(email) == source_id:
        return False
    return True


def _source_sentence(row, emails, children):
    quote = _clean(row.get('source_quote') or '')
    bound = _source_email(row, emails)
    wanted = _row_source_id(row)
    # Wording restoration must read this row's source. A saved task's
    # original may be outside today's window; token overlap with another
    # email is not permission to replace its task while retaining its id.
    if bound is None or (wanted and _email_id(bound) != wanted):
        return ''
    pool = [bound]
    if quote:
        for email in pool:
            if email is None:
                continue
            if quote.lower() in _email_text(email).lower():
                for sentence in _sentences(_email_text(email)):
                    if quote.lower() in sentence.lower():
                        return sentence
                return quote
    best = ''
    best_score = 0
    task = str(row.get('task') or '')
    task_tokens = _tokens(task)
    task_verbs = {v.lower() for v in _VERB_RE.findall(task)}
    for email in pool:
        if email is None:
            continue
        for sentence in _sentences(_email_text(email)):
            score = len(task_tokens & _tokens(sentence))
            verbs = {v.lower() for v in _VERB_RE.findall(sentence)}
            if task_verbs & verbs:
                score += 1
            if score > best_score:
                best_score = score
                best = sentence
    if best_score >= 2 or (best_score >= 1 and task_verbs):
        return best
    return ''


def _source_email(row, emails):
    wanted = str(row.get('source_email_id') or row.get('gmail_id') or
                 row.get('source_gmail_id') or '').strip()
    if wanted:
        for email in emails or []:
            if _email_id(email) == wanted:
                return email
    number = row.get('source_email_num')
    try:
        number = int(number)
    except (TypeError, ValueError):
        number = None
    if number and emails and 1 <= number <= len(emails):
        return emails[number - 1]
    subject = _subject_key(row.get('source_subject'))
    if subject:
        for email in emails or []:
            if _subject_key(email.get('subject')) == subject:
                return email
    quote = _clean(row.get('source_quote') or '').lower()
    if quote:
        for email in emails or []:
            if quote in _email_text(email).lower():
                return email
    return None


def _sentences(text):
    parts = [_clean(part) for part in _SENTENCE_RE.split(text or '')]
    return [part for part in parts if part]


def _email_text(email):
    if not isinstance(email, dict):
        return ''
    return f"{email.get('subject') or ''}\n{email.get('body') or ''}"


def _email_id(email):
    if not isinstance(email, dict):
        return ''
    return str(email.get('gmail_id') or email.get('id') or '').strip()


def _thread(email):
    if not isinstance(email, dict):
        return ''
    return str(email.get('thread_id') or email.get('threadId') or '').strip()


def _subject_key(subject):
    text = _REPLY_PREFIX_RE.sub('', str(subject or '')).strip().casefold()
    return re.sub(r'\s+', ' ', text)


def _tokens(text):
    return {token for token in re.findall(r"[a-z0-9']+", str(text or '').lower())
            if len(token) >= 4 and token not in _STOP}


def _clean(text):
    return re.sub(r'\s+', ' ', str(text or '')).strip()


def _when(email):
    if not isinstance(email, dict):
        return None
    for key in ('received_at', 'date', 'internal_date'):
        raw = email.get(key)
        if not raw:
            continue
        parsed = _parse_when(raw)
        if parsed:
            return parsed
    return None


def _parse_when(raw):
    if isinstance(raw, datetime):
        if raw.tzinfo is None:
            return raw.replace(tzinfo=timezone.utc)
        return raw
    text = str(raw).strip()
    if not text:
        return None
    if text.isdigit():
        try:
            return datetime.fromtimestamp(int(text) / 1000.0, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    try:
        parsed = datetime.fromisoformat(text.replace('Z', '+00:00'))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed
    except ValueError:
        pass
    try:
        parsed = parsedate_to_datetime(text)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed
    except (TypeError, ValueError, IndexError, OverflowError):
        return None
