"""A to-do she was asked about again, and a to-do she already did.

Founder 2026-10-01: "Can we make memory work like an agent? Person gets a
reminder email to sign up for x or a reminder to RSVP... we have the context
and memory." Then: "Both. Tested for me."

Two jobs over the family's OPEN to-dos (action_items), run right after
carry-forward and before the finalizer, so every floor and fold still
applies to what this adds:

ASKED AGAIN. A newer email that re-asks about an open to-do from an earlier
email ("Reminder: RSVP for Aiden's party", "Last chance to sign up for ...")
tags that to-do in the letter -- "Asked again Oct 1 (first asked Sep 20)" --
and moves it up the To do list. It never adds a second copy. If the writer
left the to-do out, the stored row comes back with the tag: a school asking
twice is the strongest sign a to-do matters.

ALREADY DONE. Proof she did it closes the to-do: a confirmation email that
names the same thing ("Your RSVP for Aiden's 10th birthday is confirmed"),
or her own reply in the to-do's own email thread with an answer in it
("Yes, we'll be there"). The to-do leaves the list and shows once under
"Already done" with an undo link. A to-do this closed and she reopened is
never closed by it again.

Only asks a confirmation or a reply can settle are ever closed: RSVP,
reply, register, sign up, enroll, book, reserve, submit, complete a form,
pay. "Bring", "wear", "return", "buy" are never closed by mail.

Matching is words, not guesses: the to-do's own distinctive words (kid
names and the ask verb aside, at least two) must be in the email -- all of
them for a short to-do, most of them for a long one. Evidence must be newer
than the ask.

REMINDER_MEMORY_ENABLED (default OFF) + the founder allowlist below;
REMINDER_MEMORY_ACCOUNTS may only narrow. OFF = byte-identical (the hook
never imports this module). Live builds only ever WRITE (close a to-do);
a shadow or preview build changes the letter it renders and nothing else.
SUNSET: widen after two clean founder weeks graded off delivered HTML with
no to-do wrongly closed; delete the flag when it is the default.
"""
import json
import math
import os
import re
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

REMINDER_MEMORY_ALLOWLIST = frozenset({'alixgrosbard@gmail.com'})

# Gmail budget per letter: a handful of metadata reads, never a crawl.
MAX_SOURCE_LOOKUPS = 25
MAX_SENT = 30
MAX_CONFIRMATIONS = 15
LOOKBACK_DAYS = 4
TIMEOUT_SECONDS = 8
BUDGET_SECONDS = 45

_APP_STATE_PREFIX = 'reminder_memory:done:'

# The asks a confirmation or a reply can settle.
_CLOSABLE_RE = re.compile(
    r"\b(?:rsvp|r\.s\.v\.p|reply|respond|register|registration|sign[\s-]?up|"
    r"signup|enrol+|book|reserve|submit|complete|fill\s+out|pay|payment|"
    r"confirm\s+(?:attendance|your|whether|if))\b", re.IGNORECASE)
# The asks only a REPLY in the thread can settle (a reply cannot pay).
_REPLY_CLOSABLE_RE = re.compile(
    r"\b(?:rsvp|r\.s\.v\.p|reply|respond|let\s+\w+\s+know|confirm|"
    r"sign[\s-]?up|signup|count)\b", re.IGNORECASE)
# Never closed by mail, whatever else the title says.
_NEVER_CLOSE_RE = re.compile(
    r"\b(?:bring|wear|pack|return|buy|purchase|pick\s+up|drop\s+off|"
    r"practice|read|send\s+in)\b", re.IGNORECASE)

_ASK_AGAIN_RE = re.compile(
    r"\b(?:reminder|remind(?:ing)?\s+(?:you|everyone|families|parents)|"
    r"don'?t\s+forget|do\s+not\s+forget|last\s+chance|final\s+(?:call|"
    r"reminder|notice|days?)|deadline\s+(?:is|approaching|extended)|"
    r"due\s+(?:today|tomorrow|by|this|on)|closes?\s+(?:today|tomorrow|soon|"
    r"on|this)|still\s+(?:need|time|open|accepting|missing)|"
    r"(?:have\s+not|haven'?t)\s+(?:yet\s+)?(?:rsvp|signed|registered|"
    r"responded|replied|submitted|completed|heard)|please\s+(?:rsvp|"
    r"respond|reply|sign\s+up|register|complete|submit|let\s+us\s+know)|"
    r"spots?\s+(?:left|remaining)|filling\s+up|only\s+\d+\s+(?:spots?|"
    r"days?)\s+left|not\s+too\s+late|follow(?:ing)?[\s-]up)\b",
    re.IGNORECASE)

_CONFIRM_RE = re.compile(
    r"\b(?:rsvp.{0,24}(?:confirmed|received|complet(?:e|ed))|"
    r"(?:registration|sign[\s-]?up|signup|enrol+ment|reservation|booking|"
    r"submission|payment|form).{0,24}(?:is\s+|has\s+been\s+)?(?:confirmed|"
    r"complete[d]?|received|successful(?:ly)?|submitted)|"
    r"(?:successfully|is\s+now|you\s+are\s+now|you'?re\s+now)\s+"
    r"(?:registered|enrolled|signed\s+up|submitted)|"
    r"you(?:'ve|\s+have)?\s+(?:replied|responded|rsvp'?d)|"
    r"thanks?(?:\s+you)?\s+for\s+(?:your\s+)?(?:rsvp|responding|replying|"
    r"signing\s+up|registering|registration|submitting|your\s+submission|"
    r"your\s+payment|enrolling)|"
    r"you(?:'re|\s+are)\s+(?:all\s+set|signed\s+up|registered|going|"
    r"attending|confirmed|enrolled|in)\b|"
    r"(?:have|has)\s+reserved\s+(?:your|the)\s+spot|"
    r"receipt\s+for\s+your\s+payment|payment\s+receipt)",
    re.IGNORECASE)
# A confirmation that is not one.
_NOT_DONE_RE = re.compile(
    r"\b(?:waitlist(?:ed)?|wait\s+list|pending|provisional|incomplete|"
    r"not\s+(?:yet\s+)?(?:confirmed|complete[d]?|registered|received)|"
    r"action\s+required|still\s+(?:need|requires?)|failed|declined|"
    r"unsuccessful|could\s+not|couldn'?t|expired|cancell?ed)\b",
    re.IGNORECASE)

# Her reply has an answer in it, before any quoted text.
_ANSWER_RE = re.compile(
    r"\b(?:yes|yep|yup|absolutely|definitely|we'?ll\s+be\s+there|"
    r"(?:we|i)\s+will\s+be\s+there|count\s+(?:us|me)\s+in|"
    r"(?:will|can|would\s+love\s+to)\s+(?:attend|come|make\s+it|join)|"
    r"attending|sign\s+(?:us|me|him|her|them)\s+up|(?:we|i)'?d\s+love\s+to|"
    r"see\s+you\s+(?:there|then)|no,?\s+thank(?:s|\s+you)|"
    r"can'?t\s+(?:make\s+it|come|attend|join)|"
    r"(?:won'?t|will\s+not)\s+be\s+(?:able|there|attending)|"
    r"unable\s+to\s+(?:attend|make|come|join)|regrets|(?:will|must)\s+"
    r"decline)\b", re.IGNORECASE)
_QUOTE_START_RE = re.compile(
    r"(?:\bOn\s.{0,120}?\bwrote:|-{2,}\s*Original Message|\bFrom:\s|"
    r"^\s*>)", re.IGNORECASE | re.MULTILINE)

# Ask verbs and filler that say nothing about WHICH thing.
_ASK_WORDS = frozenset({
    'rsvp', 'reply', 'respond', 'register', 'registration', 'sign', 'signup',
    'enroll', 'enrol', 'book', 'reserve', 'submit', 'complete', 'fill', 'pay',
    'payment', 'confirm', 'attendance', 'form', 'forms', 'online', 'link',
    'please', 'reminder', 'deadline', 'today', 'tomorrow',
})


def _truthy(value):
    return str(value or '').strip().lower() in ('1', 'true', 'yes', 'on')


def enabled_for(email):
    """Flag on AND on the founder list; the env list can only narrow."""
    if not _truthy(os.environ.get('REMINDER_MEMORY_ENABLED')):
        return False
    addr = (email or '').strip().lower()
    if not addr or addr not in REMINDER_MEMORY_ALLOWLIST:
        return False
    raw = (os.environ.get('REMINDER_MEMORY_ACCOUNTS') or '').strip()
    if raw:
        narrowed = {a.strip().lower() for a in raw.split(',') if a.strip()}
        return addr in narrowed
    return True


def is_closable(task):
    task = str(task or '')
    return bool(_CLOSABLE_RE.search(task)) and not _NEVER_CLOSE_RE.search(task)


def _roster(children):
    return {str((c or {}).get('name') or '').strip().lower().split(' ')[0]
            for c in (children or []) if isinstance(c, dict)} - {''}


def topic_tokens(task, child='', children=None):
    """The to-do's own words that say WHICH thing it is."""
    from source_link_repair import distinctive_tokens
    kids = _roster(children) | set(distinctive_tokens(str(child or '')))
    out = []
    for token in distinctive_tokens(task):
        if token in kids or token in _ASK_WORDS or token in out:
            continue
        out.append(token)
    return out


def _haystack(email):
    em = email or {}
    words = re.findall(
        r"[a-z0-9']+",
        ('%s %s %s' % (em.get('subject') or '',
                       em.get('sender') or em.get('from') or '',
                       em.get('body') or em.get('snippet') or '')).lower())
    words = [w[:-2] if w.endswith("'s") else w for w in words]
    return ' %s ' % ' '.join(w.strip("'") for w in words)


def mentions(task, email, child='', children=None):
    """Does `email` name the same thing as the to-do? At least two of its
    own words, all of them when it has three or fewer, 70% otherwise."""
    tokens = topic_tokens(task, child, children)
    if len(tokens) < 2:
        return False
    hay = _haystack(email)
    found = [t for t in tokens if (' %s ' % t) in hay]
    need = len(tokens) if len(tokens) <= 3 else math.ceil(0.7 * len(tokens))
    return len(found) >= max(2, need)


def _email_id(email):
    em = email or {}
    return str(em.get('gmail_id') or em.get('id') or em.get('message_id')
               or '').strip()


def email_day(email):
    """The day an email arrived, as an ISO date, or ''."""
    em = email or {}
    for key in ('received_at', 'internalDate', 'internal_date'):
        raw = str(em.get(key) or '').strip()
        if raw.isdigit():
            try:
                return datetime.fromtimestamp(
                    int(raw) / 1000, tz=timezone.utc).date().isoformat()
            except (OverflowError, ValueError, OSError):
                pass
    for key in ('source_timestamp', 'date'):
        raw = str(em.get(key) or '').strip()
        if not raw:
            continue
        if re.match(r'^\d{4}-\d{2}-\d{2}', raw):
            return raw[:10]
        try:
            return parsedate_to_datetime(raw).date().isoformat()
        except (TypeError, ValueError, IndexError):
            continue
    return ''


def _day(value):
    raw = str(value or '').strip()
    return raw[:10] if re.match(r'^\d{4}-\d{2}-\d{2}', raw) else ''


def _label(day_iso):
    try:
        return datetime.strptime(day_iso, '%Y-%m-%d').strftime('%b %-d')
    except (TypeError, ValueError):
        return ''


def _reply_text(snippet):
    text = str(snippet or '')
    cut = _QUOTE_START_RE.search(text)
    return text[:cut.start()] if cut else text


def find_asked_again(todo, emails, children=None, asked_day=''):
    """The emails, newer than the ask, that re-ask about this to-do."""
    task = str(todo.get('task') or '')
    child = str(todo.get('child_name') or todo.get('child') or '')
    source = str(todo.get('source_email_id') or '').strip()
    asked = asked_day or _day(todo.get('created_at'))
    hits = []
    for email in emails or []:
        gid = _email_id(email)
        if not gid or gid == source:
            continue
        day = email_day(email)
        if asked and (not day or day <= asked):
            continue
        subject = str(email.get('subject') or '')
        if _CONFIRM_RE.search(subject):
            continue
        text = subject + '\n' + str(email.get('body') or email.get(
            'snippet') or '')[:2000]
        if not _ASK_AGAIN_RE.search(text):
            continue
        if not mentions(task, email, child, children):
            continue
        hits.append({'gmail_id': gid, 'subject': subject, 'day': day})
    return sorted(hits, key=lambda h: h['day'])


def find_done_proof(todo, confirmations, sent, children=None,
                    asked_day='', thread_id=''):
    """Proof she already did this to-do, or None."""
    task = str(todo.get('task') or '')
    if not is_closable(task):
        return None
    child = str(todo.get('child_name') or todo.get('child') or '')
    source = str(todo.get('source_email_id') or '').strip()
    asked = asked_day or _day(todo.get('created_at'))
    for email in confirmations or []:
        gid = _email_id(email)
        if not gid or gid == source:
            continue
        day = email_day(email)
        if asked and (not day or day < asked):
            continue
        subject = str(email.get('subject') or '')
        head = subject + '\n' + str(email.get('body') or email.get(
            'snippet') or '')[:1500]
        if not _CONFIRM_RE.search(head) or _NOT_DONE_RE.search(head[:600]):
            continue
        # An RSVP receipt settles the RSVP, never the pizza payment for
        # the same party: the confirmation must be for the same KIND.
        if not (ask_kind(task) & ask_kind(head)) - {'bring'}:
            continue
        if not mentions(task, email, child, children):
            continue
        return {'how': 'confirmation', 'gmail_id': gid,
                'subject': subject, 'day': day}
    if thread_id and _REPLY_CLOSABLE_RE.search(task):
        for message in sent or []:
            if str(message.get('threadId') or message.get('thread_id')
                   or '') != thread_id:
                continue
            day = email_day(message)
            if asked and (not day or day < asked):
                continue
            reply = _reply_text(message.get('snippet') or message.get('body'))
            # A question back ("Yes -- what time?") has not settled it.
            if '?' in reply or not _ANSWER_RE.search(reply):
                continue
            return {'how': 'reply', 'gmail_id': _email_id(message),
                    'subject': str(message.get('subject') or ''), 'day': day}
    return None


# ---------------------------------------------------------------------------
# Gmail reads (read-only scope; metadata and snippets, a bounded handful)
# ---------------------------------------------------------------------------

class _Gmail:
    """Tiny read-only Gmail REST reader with a hard time budget."""

    def __init__(self, mailbox_user_id, budget_seconds=BUDGET_SECONDS):
        self.mailbox = str(mailbox_user_id or '')
        self.started = datetime.now(timezone.utc)
        self.budget = budget_seconds
        self.calls = 0
        self._token = None

    def _left(self):
        spent = (datetime.now(timezone.utc) - self.started).total_seconds()
        return self.budget - spent

    def _get(self, path, params):
        if self._left() <= 0:
            return None
        try:
            import requests
            if self._token is None:
                from auth import get_user_credentials
                creds = get_user_credentials(
                    self.mailbox, refresh_timeout_seconds=TIMEOUT_SECONDS)
                self._token = str(getattr(creds, 'token', '') or '')
            if not self._token:
                return None
            self.calls += 1
            response = requests.get(
                'https://gmail.googleapis.com/gmail/v1/users/me/' + path,
                params=params,
                headers={'Authorization': f'Bearer {self._token}'},
                timeout=min(TIMEOUT_SECONDS, max(1, self._left())))
            if getattr(response, 'status_code', 0) != 200:
                return None
            return response.json()
        except Exception:
            return None

    def search(self, query, limit):
        data = self._get('messages', {'q': query, 'maxResults': limit})
        return [str(m.get('id')) for m in (data or {}).get('messages') or []
                if isinstance(m, dict) and m.get('id')]

    def meta(self, message_id):
        data = self._get('messages/' + str(message_id), {
            'format': 'metadata',
            'metadataHeaders': ['Subject', 'From', 'Date']})
        if not isinstance(data, dict):
            return None
        headers = {str(h.get('name') or '').lower(): str(h.get('value') or '')
                   for h in (data.get('payload') or {}).get('headers') or []
                   if isinstance(h, dict)}
        return {'gmail_id': str(data.get('id') or message_id),
                'threadId': str(data.get('threadId') or ''),
                'internalDate': str(data.get('internalDate') or ''),
                'subject': headers.get('subject', ''),
                'sender': headers.get('from', ''),
                'date': headers.get('date', ''),
                'snippet': _unescape(data.get('snippet') or '')}

    def full(self, message_id):
        try:
            from amendment_source_context import fetch_original_source
        except Exception:
            return None
        if self._left() <= 0:
            return None
        self.calls += 1
        return fetch_original_source(self.mailbox, message_id)


def _unescape(text):
    import html
    return html.unescape(str(text or ''))


CONFIRMATION_QUERY = (
    '-in:sent -in:chats (confirmed OR confirmation OR registered OR '
    '"you replied" OR "you responded" OR "thank you for signing up" OR '
    '"thanks for signing up" OR "thank you for registering" OR '
    '"thanks for your rsvp" OR "you\'re all set" OR "you are all set" OR '
    '"payment received" OR "submission received")')


def gather_evidence(reader, todos, lookback_days=LOOKBACK_DAYS):
    """Read what the proof needs: each to-do's source thread and day, her
    sent mail, and recent confirmation emails. Bounded and read-only."""
    sources = {}
    for todo in todos[:MAX_SOURCE_LOOKUPS]:
        source = str(todo.get('source_email_id') or '').strip()
        if not source or source in sources:
            continue
        if not re.match(r'^[A-Za-z0-9]{6,}$', source):
            continue  # texts, uploads and forwards have no Gmail thread
        sources[source] = reader.meta(source) or {}
    sent = []
    for message_id in reader.search(
            f'in:sent newer_than:{int(lookback_days)}d', MAX_SENT):
        meta = reader.meta(message_id)
        if meta:
            sent.append(meta)
    confirmations = []
    for message_id in reader.search(
            f'newer_than:{int(lookback_days)}d {CONFIRMATION_QUERY}',
            MAX_CONFIRMATIONS):
        email = reader.full(message_id)
        if email:
            confirmations.append(email)
    return sources, sent, confirmations


# ---------------------------------------------------------------------------
# Applying it to a letter
# ---------------------------------------------------------------------------

_ASK_FAMILIES = (
    ('answer', re.compile(r"\b(?:rsvp|r\.s\.v\.p|reply|respond|confirm|"
                          r"let\s+\w+\s+know)\b", re.IGNORECASE)),
    ('enroll', re.compile(r"\b(?:register|registration|sign[\s-]?up|signup|"
                          r"enrol+)\b", re.IGNORECASE)),
    ('pay', re.compile(r"\b(?:pay|payment|fee|deposit|tuition)\b",
                       re.IGNORECASE)),
    ('form', re.compile(r"\b(?:submit|complete|fill\s+out|form|"
                        r"permission|waiver)\b", re.IGNORECASE)),
    ('book', re.compile(r"\b(?:book|reserve|schedule)\b", re.IGNORECASE)),
    ('bring', re.compile(r"\b(?:bring|wear|pack|return|buy|purchase|"
                         r"send\s+in|pick\s+up|drop\s+off)\b",
                         re.IGNORECASE)),
)


def ask_kind(task):
    """What KIND of thing the to-do asks: answering, signing up, paying...
    "RSVP to the party" and "Buy a gift for the party" share a topic and
    are different to-dos; closing one must never touch the other."""
    return frozenset(name for name, rx in _ASK_FAMILIES
                     if rx.search(str(task or '')))


def _row_ids(row):
    return {str(row.get(k)) for k in (
        '_state_item_id', '_carried_id', 'item_id', 'action_id', '_action_id',
        'id') if row.get(k)}


def _matching_rows(todo, rows, children=None):
    from carry_forward import topic_covered
    item_id = str(todo.get('item_id') or '')
    task = str(todo.get('task') or '')
    child = str(todo.get('child_name') or '')
    out = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            continue
        if item_id and item_id in _row_ids(row):
            out.append(index)
            continue
        title = str(row.get('task') or row.get('title') or '')
        if (title and ask_kind(title) == ask_kind(task)
                and topic_covered(task, child, [(title, row.get('child'),
                                                 'action')],
                                  children=children, kind='action')):
            out.append(index)
    return out


def asked_again_line(first_day, again_day):
    again = _label(again_day)
    first = _label(first_day)
    if again and first and first != again:
        return f'Asked again {again} (first asked {first})'
    return f'Asked again {again}' if again else 'Asked again'


def plan(todos, emails, sources, sent, confirmations, children=None,
         reopened=frozenset()):
    """Pure: what to tag and what to close. Each entry names its proof."""
    asked, done = [], []
    for todo in todos:
        item_id = str(todo.get('item_id') or '')
        source = str(todo.get('source_email_id') or '').strip()
        meta = sources.get(source) or {}
        asked_day = email_day(meta) or _day(todo.get('created_at'))
        proof = None
        if item_id not in reopened:
            proof = find_done_proof(
                todo, confirmations, sent, children=children,
                asked_day=asked_day, thread_id=meta.get('threadId') or '')
        if proof:
            done.append({'todo': todo, 'proof': proof})
            continue
        hits = find_asked_again(todo, emails, children=children,
                                asked_day=asked_day)
        if hits:
            asked.append({'todo': todo, 'hits': hits,
                          'first_day': asked_day,
                          'line': asked_again_line(asked_day,
                                                   hits[-1]['day'])})
    return {'asked_again': asked, 'done': done}


def _reopened(db, todos):
    out = set()
    for todo in todos:
        item_id = str(todo.get('item_id') or '')
        if not item_id:
            continue
        try:
            if db.get_app_state(_APP_STATE_PREFIX + item_id):
                out.add(item_id)
        except Exception:
            out.add(item_id)  # cannot tell: never close it
    return out


def _open_todos(db, user_id, today_iso):
    try:
        return [t for t in (db.get_open_action_items(
            user_id, as_of=today_iso) or []) if isinstance(t, dict)]
    except Exception as exc:
        print(f'[reminder-memory] open to-dos read failed: {exc}')
        return []


def apply(db, user_id, parsed, emails, today_iso, children=None,
          persist=False, live_fetch=True, reader=None):
    """Tag re-asked to-dos and close done ones in this letter. Fail-open:
    any error returns the letter unchanged."""
    parsed = parsed if isinstance(parsed, dict) else {}
    try:
        todos = [t for t in _open_todos(db, user_id, today_iso)
                 if _day(t.get('created_at')) < today_iso]
        if not todos:
            parsed['_reminder_memory'] = {'open': 0}
            return parsed
        sources, sent, confirmations = {}, [], []
        if live_fetch:
            reader = reader or _Gmail(user_id)
            sources, sent, confirmations = gather_evidence(reader, todos)
        result = plan(todos, list(emails or []), sources, sent,
                      list(confirmations) + list(emails or []),
                      children=children, reopened=_reopened(db, todos))
        actions = list(parsed.get('action_items') or [])
        removed = set()
        already_done = []
        for entry in result['done']:
            todo, proof = entry['todo'], entry['proof']
            for index in _matching_rows(todo, actions, children):
                removed.add(index)
            already_done.append({
                'item_id': str(todo.get('item_id') or ''),
                'task': str(todo.get('task') or ''),
                'child': str(todo.get('child_name') or ''),
                'how': proof['how'], 'day': proof.get('day') or '',
                'subject': proof.get('subject') or ''})
            print(f"[reminder-memory] done ({proof['how']}): "
                  f"{str(todo.get('task'))[:80]!r}")
            if persist and todo.get('item_id'):
                try:
                    db.set_app_state(
                        _APP_STATE_PREFIX + str(todo['item_id']),
                        json.dumps({'how': proof['how'],
                                    'gmail_id': proof.get('gmail_id'),
                                    'day': proof.get('day'),
                                    'at': today_iso}))
                    db.mark_action_done(str(todo['item_id']))
                except Exception as exc:
                    print(f'[reminder-memory] close failed: {exc}')
        actions = [row for index, row in enumerate(actions)
                   if index not in removed]
        tagged = restored = 0
        from carry_forward import _letter_row
        for entry in result['asked_again']:
            todo = entry['todo']
            indexes = _matching_rows(todo, actions, children)
            if not indexes:
                row = _letter_row(todo, 'action')
                row['_carried_id'] = str(todo.get('item_id') or '')
                actions.append(row)
                indexes = [len(actions) - 1]
                restored += 1
            for index in indexes:
                actions[index]['_asked_again'] = True
                actions[index]['_memory_line'] = entry['line']
            tagged += 1
            print(f"[reminder-memory] asked again: "
                  f"{str(todo.get('task'))[:80]!r} ({entry['line']})")
        parsed['action_items'] = actions
        if already_done:
            parsed['_already_done'] = already_done
        parsed['_reminder_memory'] = {
            'open': len(todos), 'asked_again': tagged, 'restored': restored,
            'done': len(already_done), 'sent_read': len(sent),
            'confirmations_read': len(confirmations),
            'gmail_calls': getattr(reader, 'calls', 0) if reader else 0}
        print(f'[reminder-memory] uid={user_id} as_of={today_iso} '
              + ' '.join(f'{k}={v}' for k, v in sorted(
                  parsed['_reminder_memory'].items())))
    except Exception as exc:
        print(f'[reminder-memory] skipped (fail-open): {exc}')
    return parsed


def replay_report(db, user_id, today_iso=None, days=LOOKBACK_DAYS,
                  children=None, reader=None, max_inbox=40):
    """Read-only check on the family's real mail: what this WOULD tag and
    close today, with the proof for each. Writes nothing, sends nothing."""
    today_iso = today_iso or date.today().isoformat()
    todos = [t for t in _open_todos(db, user_id, today_iso)
             if _day(t.get('created_at')) < today_iso]
    reader = reader or _Gmail(user_id, budget_seconds=90)
    sources, sent, confirmations = gather_evidence(reader, todos, days)
    inbox = []
    for message_id in reader.search(
            f'newer_than:{int(days)}d -in:sent -in:chats', max_inbox):
        email = reader.full(message_id)
        if email:
            inbox.append(email)
    result = plan(todos, inbox, sources, sent, list(confirmations) + inbox,
                  children=children, reopened=_reopened(db, todos))

    def _todo(t):
        return {'item_id': t.get('item_id'), 'task': t.get('task'),
                'child': t.get('child_name'), 'deadline': t.get('deadline'),
                'created': _day(t.get('created_at'))}
    return {
        'as_of': today_iso, 'days': days, 'open_todos': len(todos),
        'closable': sum(1 for t in todos if is_closable(t.get('task'))),
        'read': {'inbox': len(inbox), 'sent': len(sent),
                 'confirmations': len(confirmations),
                 'gmail_calls': reader.calls},
        'would_close': [dict(_todo(e['todo']), proof=e['proof'])
                        for e in result['done']],
        'asked_again': [dict(_todo(e['todo']), line=e['line'],
                             emails=e['hits']) for e in result['asked_again']],
    }


def render_done_html(records, base_url, esc):
    if not records:
        return ''
    rows = []
    for record in records:
        how = ('you replied' if record.get('how') == 'reply'
               else 'confirmation email')
        when = _label(record.get('day') or '')
        proof = how + (' ' + when if when else '')
        undo = ''
        if record.get('item_id') and base_url:
            undo = (f' &middot; <a href="{esc(base_url)}/undone/'
                    f'{esc(record["item_id"])}" style="color:#4A7AE5;'
                    f'text-decoration:none;">Not done? Undo</a>')
        rows.append(
            '<div class="dn-row-detail" style="font-family:Nunito,Arial,'
            'sans-serif;font-size:14px;color:#3A3A44;margin:0 0 8px 0;">'
            + esc(record.get('task') or '')
            + '<br><span style="font-size:12px;color:#8A8A94;">'
            + esc(proof) + '</span>' + undo + '</div>')
    return ('<!--dn-eyebrow--><div class="dn-section-heading" '
            'data-dn-already-done="1" style="font-family:Nunito,Arial,'
            'sans-serif;font-size:12px;font-weight:800;color:#8A8A94;'
            'letter-spacing:2.4px;text-transform:uppercase;'
            'margin:26px 0 10px 0;">Already done</div>' + ''.join(rows))


def render_done_text(records, base_url):
    if not records:
        return []
    lines = ['', 'ALREADY DONE']
    for record in records:
        how = ('you replied' if record.get('how') == 'reply'
               else 'confirmation email')
        when = _label(record.get('day') or '')
        lines.append('- ' + str(record.get('task') or '')
                     + ' (' + how + (' ' + when if when else '') + ')')
        if record.get('item_id') and base_url:
            lines.append(f"  Not done? {base_url}/undone/{record['item_id']}")
    return lines
