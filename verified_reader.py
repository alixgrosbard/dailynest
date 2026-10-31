"""The verified reader (phase 1, SHADOW ONLY): the new way DailyNest reads a
family's email and keeps their list of kid items.

Today's letter is one model's read of a two-day window, reshaped by dozens
of rule, fold and editor steps, with loose saved rows as memory. That is
how a letter ends up with a wrong date or keeps telling a parent to RSVP to
a party she already answered. The new design has five parts, each with one
job:

    INBOX COPY -> ITEM STORE -> ONE READER -> CODE CHECKS -> TODAY'S LAYOUT

* INBOX COPY. New mail since a saved cursor, not a fixed two-day window.
  The cursor only moves past messages the reader gave a decision on, so a
  missed day or a failed read catches up with no gap. The first run reads
  back 120 days of kid mail in batches (the "cold read"). The originals
  behind every open item are kept (encrypted) so re-reading an old source
  costs no Gmail call. Our own letters are never evidence.
* ITEM STORE. One card per real-world thing: kind, kid, title, and every
  fact (start, end, time, place, deadline, repeat) stored as
  {value, message id, exact quote, message time}. An item lives until it is
  over. Kept per family in `app_state` (the database that sits on the
  persistent disk), the same place the letter ledger shadow keeps its JSON.
* ONE READER. One Claude call per family per day for the daily read (the
  first run's read-back uses separate batches, one call each; Anthropic
  direct, streaming). It returns CHANGES only (new / update / same_as / close /
  cancel), every fact with a message id and an exact quote.
* CODE CHECKS. Code verifies, never rewrites: the quote is in the cited
  message (and not only in a reply header or quoted "On ... wrote" text);
  the date, time or place is in the quote (relative words read from that
  message's sent date); a deadline is the date a deadline cue governs in its
  own clause; titles and notes carry no unverified date, time or amount; a
  move is about this item, and two emails that disagree make the row "to
  confirm"; a close settles the same kind of obligation; the weekday
  agrees; an end date sits inside a quoted range; a newer email wins; her
  own sent mail and any question never supply a date, time or place; a
  failed fact is BLANKED and the item stays. Nothing is ever deleted.
* TODAY'S LAYOUT. Verified, open, due items go into today's one-brain
  renderer (the same sections, weather, buttons, kid pills and See email
  links), in a read-only, no-model, no-persist, no-send render. The editing
  steps that reshape a letter after the writer are skipped.

Phase 1 sends nothing to anyone. `verified_reader_daily.py` is the runner:
a 15-minute scheduler tick that builds one shadow letter per family per
local day and keeps the rendered HTML, a store snapshot and a run report as
a shadow artifact. Flag ``VERIFIED_READER_SHADOW`` (default OFF).

`run_step` is the one entry the runner calls. It never raises: it returns a
report dict, with ``error`` set on failure.
"""
import json
import math
import os
import re
import time
from datetime import date, datetime, timedelta, timezone
from email.utils import parseaddr
from zoneinfo import ZoneInfo

import date_reader
import simple_letter as sl

VERSION = 1
DEFAULT_MODEL = 'claude-opus-5-5'
MODEL_ENV = 'VERIFIED_READER_MODEL'
MAX_TOKENS = 40000

BODY_CAP = 20000            # characters of one message's own words
ATTACH_CAP = 30000          # characters of an attachment's extracted text
QUOTED_TAIL_CAP = 3000      # a quoted reply tail is kept, but only this much
BULK_CAP = 600              # an obvious bulk message is shortened to this
COLD_DAYS = 120
COLD_BATCH_CHARS = 520000   # ~140k tokens of mail per cold batch (plus rules and index)
COLD_MAX_EMAILS = 500
PROMPT_CHAR_BUDGET = 640000
STRIP_DAYS = 70             # the calendar strip the reader reads dates off
OVERDUE_TODO_DAYS = 3       # a to-do this far past due is no longer offered
CLOSED_KEEP_DAYS = 60       # closed items stay linkable this long
CACHE_KEEP_DAYS = 30        # an original is kept this long after its item closes
SOURCE_FETCH_MAX = 40       # originals fetched from Gmail in one run
SOURCE_FETCH_SECONDS = 60
# Picture-only content (images, scanned PDFs) is not read in phase 1: the gather never calls a vision model.
PICTURES_NOTE = ('phase 1 does not read picture-only content (images and scanned PDFs); '
                 'text, text PDFs, Word, Excel and calendar files are read')
MAX_MSG_FAILS = 3           # a message that fails this often is flagged
GATHER_CAP = 300
HORIZON_DAYS = 60           # how far ahead the renderer shows events
KEEP_RUNS = 20
DECISIONS_KEEP = 2000        # per-message decisions kept (newest by day)

FACT_FIELDS = ('start', 'end', 'time', 'place', 'deadline', 'repeat')
# Facts that name a day, a clock or a place: only fresh, un-quoted words of
# someone else's message may supply them.
_STRICT_FIELDS = ('start', 'end', 'deadline', 'time', 'place', 'repeat')

# ---------------------------------------------------------------------------
# The reader's rules (ported from the prototype's rules_v3.txt). The kid
# names are filled in per family; nothing else is family-specific.
# ---------------------------------------------------------------------------

RULES = """You read a parent's email and keep her family's list of kid items up to date. An item is one real-world thing for
her kids: an EVENT (something happens), a TODO (she must do something: RSVP, sign up, pay, return a form, bring
something), or a CHANGE is expressed as an update/cancel of an item. Today's date and the calendar strip are above.
You are given: the OPEN ITEMS index (each fact with the words that support it), the original emails behind those
items, and NEW MAIL since the last read. Messages are labelled M1, M2... with their Sent time. Items are labelled
I1, I2...; name new items N1, N2...

Rules:
1. Every date, time, place, deadline and kid needs a quote: words copied EXACTLY (character for character) from one
   message, cited by its M-label. Keep quotes short (a phrase or one sentence). No quote -> null. Null is fine; a
   wrong date is the worst mistake.
2. An event's day and a to-do's deadline are different facts. A deadline exists only where the words say due, by,
   before, deadline, no later than, until, closes, or "RSVP/register/pay/return/reply by". "Party Nov 8, RSVP by
   Oct 14": event Nov 8, to-do deadline Oct 14. A to-do with no such words has deadline null, even when its event has
   a date. Link a to-do to its event with event_of.
3. Deadline type copies the words: "by / due / no later than X" is "by"; "before X" is "before" (keep X as written,
   never subtract a day); "on X" is "on".
4. Read each thread oldest to newest, and all mail by its Sent time. When a newer message changes, moves, cancels or
   confirms something, the item takes the newer facts and keeps its I-label. A newer message that leaves a fact out
   does not erase it. A change can arrive in a different thread from the original.
5. Resolve tomorrow / this Friday / next week / a bare weekday from the Sent date of the message that says it, using
   the calendar strip. A Sent date, a reminder's own date, or a reply header ("On Tue, Oct 20 ... wrote") is never an
   event date.
6. A weekday and a date must agree on the strip. If the email's weekday and date disagree, set the date null and
   certainty "planned", and say so in note.
7. An end date only when the message states a range ("Nov 5-6", "through Nov 9"). "6-9 PM" is a time on one day.
8. A repeating thing ("Sundays 9:30", "every Wednesday through Dec 16") is ONE item with repeat; never list dated
   copies. A cancelled single week of it is its own CHANGE item (cancel with a quote).
9. Goal, hope, plan to, tentatively, TBD, pending, tryouts-not-yet-decided: certainty "planned". Quote the word.
10. The same real-world thing as an existing item (reworded, rescheduled, reminded) uses that item's I-label, never
    a new N-label. Different kids or occasions are different items.
11. Return ONLY items that are new or change (update, same_as, close, cancel). An open item you do not mention is
    unchanged: never list it. "close" only when a message says done,
    received, paid, full, or over, or its day has passed with nothing left to do; "cancel" only on a message saying
    cancelled; quote it. Silence never closes. Her own sent reply that answers an ask (e.g. RSVP yes/no) closes that
    to-do (quote her words).
    Her own reply of "unsubscribe", "remove me" or "not interested" to a sender closes that sender's open to-dos
    (quote her words).
12. Name a kid only when the message names them, or a stated grade/class fits exactly one kid; quote it. Whole
    household or school-wide = "Family". Otherwise "".
13. Include kid events through the next 120 days and every still-open obligation, however old its email. Leave out
    ads, receipts with nothing to do, adult-only events, and other families' logistics that need nothing from her.
    A school, class or parent-association newsletter or announcement lists many things: every event or request in it
    dated within the next 120 days that is for her kids' grade or class, or open to the whole school or all families,
    is its own item (kid "Family" when school-wide), even when optional. That includes no school, no bus service,
    early dismissal, and drop-off or sign-up deadlines. Leave out items for other grades. A message already linked to
    one item can still hold other items; check every line of it.
14. Every NEW message gets a decision: the item labels it touched, or "no_kid_content" with a short reason.
15. Quoted reply text inside a message ("> ..." lines, or everything after "On <date> ... wrote:") is as old as the
    message it quotes. Never use it to set or change a fact; cite the original message when it is shown. A FORWARDED
    message ("Forwarded message" block) IS a valid source, but it is as old as the forwarded original's own date.
16. Her own sent messages, and any sentence that is a question or a proposal ("could we do the 9th?"), can confirm,
    decline or close something, but never supply a date, time or place.
17. When one sentence holds two or more dates or times (doors vs start, RSVP-by vs party, sent day vs event), use the
    one whose role matches the field and say the roles in note. A move must be stated as a move ("moved to",
    "rescheduled", "new date", "instead of", "will now be"); a later email describing a different part of a schedule
    is not a move. When unsure whether something moved, keep the old fact, set certainty "planned", and say why in note.

Answer with ONE JSON object only, no prose, in this shape:
{"messages":[{"m":"M3","decision":"items","items":["I2","N1"]},{"m":"M4","decision":"no_kid_content","reason":"..."}],
 "items":[
  {"ref":"I5","action":"update", "title":"...", ...only the facts that changed below..., "evidence":{"start":{"m":"M9","q":"..."}}},
  {"ref":"I7","action":"close"|"cancel","evidence":{"status":{"m":"M8","q":"..."}}},
  {"ref":"N1","action":"new"|"same_as","same_as":"I4"(only for same_as),
   "kind":"event"|"todo","title":"short title","kid":{KID_ENUM},
   "start":"YYYY-MM-DD"|null,"end":"YYYY-MM-DD"|null,"time":"3:30 PM"|null,"place":"..."|null,
   "deadline":{"date":"YYYY-MM-DD","type":"by"|"before"|"on"}|null,
   "repeat":{"weekdays":["Wed"],"from":"YYYY-MM-DD"|null,"until":"YYYY-MM-DD"|null}|null,
   "event_of":"I6"|"N2"|null,"certainty":"confirmed"|"planned","note":"one short helpful line"|null,
   "evidence":{"start":{"m":"M3","q":"exact words"},"end":{...},"time":{...},"place":{...},"deadline":{...},"kid":{...},"repeat":{...}}}
 ]}
For "update", give the title and ONLY the facts that changed, each with its evidence; a fact you leave out keeps its
stored value.
"""

COLD_NOTE = ('THIS IS AN OLDER-MAIL READ-BACK. The messages below are older mail, read once to build the list. '
             'Make items only for things still ahead of TODAY or obligations still open; leave out anything '
             'already over. Everything else in the rules applies.')


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _log(message):
    print(f'[verified-reader] {message}')


def norm(s):
    """Casefolded, smart punctuation flattened, whitespace collapsed: the
    one reading used for 'is this quote in that message'."""
    s = (s or '').replace('’', "'").replace('‘', "'").replace('“', '"')
    s = s.replace('”', '"').replace('–', '-').replace('—', '-').replace('\xa0', ' ')
    return re.sub(r'\s+', ' ', s).strip().lower()


def msg_text(m):
    return f"{m.get('subject', '')}\n{m.get('body', '')}"


def zone_for(name):
    try:
        return ZoneInfo(name or 'America/New_York')
    except Exception:
        return ZoneInfo('America/New_York')


def reader_model():
    """The model that reads. Anthropic direct; env VERIFIED_READER_MODEL
    may change it."""
    return (os.environ.get(MODEL_ENV) or '').strip() or DEFAULT_MODEL


def _day(value):
    try:
        return date.fromisoformat(str(value or '')[:10])
    except Exception:
        return None


# ---------------------------------------------------------------------------
# The family: roster, owner addresses, one context object
# ---------------------------------------------------------------------------

def _grade_text(child):
    for key in ('current_grade', 'grade'):
        value = child.get(key)
        if value is None or value == '':
            continue
        try:
            import oneshot_digest
            label = oneshot_digest._grade_label({'grade': value})
            if label:
                return label
        except Exception:
            pass
        return str(value)
    return ''


def roster_lines(children):
    """One line per kid: name, nicknames, grade, class, school, programs."""
    lines = []
    for c in children or []:
        name = str((c or {}).get('name') or '').strip()
        if not name:
            continue
        bits = [name + ':']
        parts = []
        nick = c.get('nicknames') or []
        if isinstance(nick, str):
            nick = [nick]
        nick = [str(n).strip() for n in nick if str(n).strip()]
        if nick:
            parts.append('also called ' + ', '.join(nick))
        grade = _grade_text(c)
        if grade:
            parts.append(grade)
        cls = str(c.get('class_identifier') or c.get('class_name') or '').strip()
        if cls:
            parts.append('class ' + cls)
        school = str(c.get('school') or '').strip()
        if school:
            parts.append(school)
        camp = str(c.get('camp') or '').strip()
        if camp:
            parts.append('camp/programs: ' + camp)
        lines.append(' '.join(bits) + ' ' + ', '.join(parts) if parts else name)
    return lines or ['(no kids on file)']


def kid_names(children):
    return [str((c or {}).get('name') or '').strip() for c in children or []
            if str((c or {}).get('name') or '').strip()]


def kid_enum(names):
    """The schema's kid choice, from the family's own roster."""
    return '|'.join([json.dumps(n) for n in names] + ['"Family"', '""'])


# Words every school name has: they say nothing about THIS family's school.
_GENERIC_SCHOOL_WORDS = frozenset({
    'school', 'schools', 'academy', 'elementary', 'middle', 'high', 'the', 'and', 'for', 'day',
    'class', 'grade', 'public', 'private', 'preschool', 'center', 'learning', 'community'})
MIN_SKIP_REASON = 6          # a skipped message that names a kid needs a reason this long


class Ctx:
    """Everything about the family a check or a bundle needs."""

    def __init__(self, user_id='', email='', tz='America/New_York',
                 children=None, owner_addresses=()):
        self.user_id = str(user_id or '')
        self.email = str(email or '').strip().lower()
        self.tz = tz if isinstance(tz, ZoneInfo) else zone_for(tz)
        self.children = [c for c in (children or []) if (c or {}).get('name')]
        self.names = kid_names(self.children)
        self.roster = roster_lines(self.children)
        owners = {self.email} if self.email else set()
        owners.update(str(a).strip().lower() for a in owner_addresses if a)
        self.owner_addresses = {a for a in owners if a}
        words = set()
        for c in self.children:
            for key in ('name', 'school', 'class_identifier', 'class_name'):
                for w in re.findall(r'[a-z0-9]{3,}', norm(c.get(key))):
                    if w not in _GENERIC_SCHOOL_WORDS:
                        words.add(w)
            nick = c.get('nicknames') or []
            for n in ([nick] if isinstance(nick, str) else nick):
                for w in re.findall(r'[a-z0-9]{3,}', norm(n)):
                    words.add(w)
        self.family_words = words
        self.gather_end = None          # set by the default gather when it read only part of the gap
        self.gather_unresolved = False  # the mail was too dense to read in slices
        self.fetch_failed = {}          # listed messages whose detail fetch failed: id -> time (or None)
        self.decided_context = {}       # thread id -> ids of already-decided mail in the window

    def kid_aliases(self, name):
        """The kid's name and nicknames, normalized."""
        out = {norm(name)}
        for c in self.children:
            if norm(c.get('name')) != norm(name):
                continue
            nick = c.get('nicknames') or []
            for n in ([nick] if isinstance(nick, str) else nick):
                if norm(n):
                    out.add(norm(n))
        return {a for a in out if a}


def is_owner_sender(sender, ctx):
    addr = parseaddr(str(sender or ''))[1].strip().lower()
    if addr and addr in ctx.owner_addresses:
        return True
    return any(a and a in str(sender or '').lower() for a in ctx.owner_addresses)


# ---------------------------------------------------------------------------
# Messages
# ---------------------------------------------------------------------------

def _is_ours(em):
    """Our own letters, confirmations and round-ups: never evidence."""
    try:
        import oneshot_digest
        return bool(oneshot_digest._is_daily_nest_generated_email(em))
    except Exception:
        addr = parseaddr(str((em or {}).get('sender') or (em or {}).get('from')
                             or ''))[1].strip().lower()
        return addr.endswith('@dailynest.io')


# An attribution is "On <date> <name> <email> wrote:", on one line or wrapped
# over exactly two (Gmail does that). It must carry a date or an email address,
# so ordinary prose ("On Friday the second graders wrote: thank-you cards")
# is not mistaken for one.
_ON_WROTE_RE = re.compile(
    r'^[ \t>]*on\s(?:[^\n]{0,200}|[^\n]{0,200}\n[^\n]{0,200})wrote:', re.I | re.M)
_ATTRIBUTION_FACT_RE = re.compile(
    r'@|\b\d{1,2}[/.-]\d{1,2}(?:[/.-]\d{2,4})?\b|\b\d{4}\b|\b\d{1,2}:\d{2}\b|'
    r'\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+\d{1,2}\b', re.I)


def _attribution_spans(text):
    """(start, end) of every real "On ... wrote:" attribution in `text`."""
    return [(h.start(), h.end()) for h in _ON_WROTE_RE.finditer(text)
            if _ATTRIBUTION_FACT_RE.search(h.group(0))]

def _cap_quoted_tail(prose, cap=QUOTED_TAIL_CAP):
    """Keep the quoted tail of a reply (the reader may need the original
    when it is not in the bundle) but not all of it."""
    spans = _attribution_spans(prose)
    if not spans:
        return prose
    at = spans[0][0]
    tail = prose[at:]
    if len(tail) <= cap:
        return prose
    return prose[:at] + tail[:cap] + '\n[quoted text cut]'


def body_for_reader(em):
    """The words the reader sees for one email: its own prose (capped), the
    quoted tail kept but capped, and the attachment text under its marker
    (capped separately)."""
    raw = em.get('body') or em.get('snippet') or ''
    try:
        import attachment_text
        import oneshot_digest as od
        prose, attach = attachment_text.split_attachment(raw)
        text = od._cap(od._scrub_noise(_cap_quoted_tail(prose)), BODY_CAP)
        if attach:
            block = od._cap(od._scrub_noise(attach), ATTACH_CAP)
            text = (text.rstrip() + '\n\n' + block).strip() if text.strip() else block
        return text
    except Exception:
        return str(raw)[:BODY_CAP]


def make_msg(em, tz):
    """A gathered email dict -> the reader's message record, or None when it
    has no id or no readable sent time (such mail cannot be dated)."""
    if not isinstance(em, dict):
        return None
    gid = sl._email_id(em)
    sent = sl._sent_instant(em)
    if not gid or sent is None:
        return None
    n_att, failures = sl.attachment_info(em)
    att = 'none'
    if n_att:
        att = f'{n_att} attachment(s) read'
        if failures:
            att += ' (' + ', '.join(failures) + ')'
    return {
        'id': gid,
        'thread_id': str(em.get('thread_id') or em.get('threadId') or gid),
        'when': sent.astimezone(tz),
        'from': str(em.get('sender') or em.get('from') or ''),
        'subject': str(em.get('subject') or ''),
        'body': body_for_reader(em),
        'attachments': att,
        'labels': str(em.get('labels') or ''),
        'ours': _is_ours(em),
        'raw_len': len(str(em.get('body') or '')),
    }


def msg_to_json(m):
    out = {k: v for k, v in m.items() if k != 'when'}
    out['when'] = m['when'].isoformat()
    return out


def msg_from_json(d, tz):
    m = dict(d)
    when = datetime.fromisoformat(d['when'])
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    m['when'] = when.astimezone(tz)
    return m


def sender_address(m):
    return parseaddr(str(m.get('from') or ''))[1].strip().lower()


_BULK_SENDER_RE = re.compile(
    r'(no-?reply|donotreply|newsletter|marketing|promo|deals|offers|updates?@|'
    r'notifications?@|mailer|campaign)', re.I)
_KID_WORDS = re.compile(
    r'\b(school|class|grade|teacher|coach|practice|camp|party|birthday|rsvp|'
    r'pre-?k|kindergarten|playdate|recital|tournament|game|lesson|field trip|'
    r'permission|dismissal|conference|pta|pto)\b', re.I)


def is_bulk(m, ctx, senders=None):
    """Obvious bulk mail, shortened to a few lines: promotion-labelled or
    bulk-looking sender, never a source of a kid item before, and the text
    names no kid, school, grade or activity."""
    if 'CATEGORY_PROMOTIONS' not in m.get('labels', '') and not \
            _BULK_SENDER_RE.search(sender_address(m)):
        return False
    if (senders or {}).get(sender_address(m)):
        return False
    text = msg_text(m)[:4000]
    low = norm(text)
    if any(norm(n) in low for n in ctx.names):
        return False
    if ctx.family_words and any(re.search(r'\b' + re.escape(w) + r'\b', low)
                                for w in ctx.family_words if len(w) >= 4):
        return False
    return not _KID_WORDS.search(text)


# ---------------------------------------------------------------------------
# The item store (one JSON per family, in app_state) and the original-mail
# cache (encrypted, one row per message)
# ---------------------------------------------------------------------------

STORE_KEY = 'verified_reader:store:{uid}'
STORE_PREV_KEY = 'verified_reader:store_prev:{uid}'
CACHE_KEY = 'verified_reader:msg:{uid}:{mid}'


def new_store(user_id='', email=''):
    return {'version': VERSION, 'user_id': str(user_id or ''),
            'email': str(email or '').strip().lower(), 'next_id': 1,
            'cursor': None, 'cold': {'status': 'pending'}, 'items': {},
            'senders': {}, 'decisions': {}, 'fails': {}, 'cached': {},
            'last_daily': None, 'runs': []}


def _encrypt(text):
    from token_manager import encrypt_token
    return encrypt_token(text)


def _decrypt(text):
    from token_manager import decrypt_token
    return decrypt_token(text)


def _unpack(raw):
    """The stored text for one app_state value: decrypted, or (a value
    written before the store was encrypted) read as the JSON it is."""
    if raw is None:
        return None
    if str(raw).lstrip().startswith('{'):
        return raw
    return _decrypt(raw)


def _valid_store(raw):
    try:
        data = json.loads(_unpack(raw))
    except Exception:
        return None
    if isinstance(data, dict) and isinstance(data.get('items'), dict):
        return data
    return None


def load_store(user_id, email=''):
    """The family's store, or a blank one when none exists yet. A store that
    exists but cannot be read raises -- it is never read as "no store"."""
    import app_state
    raw = app_state.get(STORE_KEY.format(uid=user_id))
    if raw is None:
        return new_store(user_id, email)
    data = _valid_store(raw)
    if data is None:
        prev = app_state.get(STORE_PREV_KEY.format(uid=user_id))
        data = _valid_store(prev) if prev else None
        if data is None:
            raise ValueError('the verified-reader store is unreadable')
        _log(f'LOUD: store for {user_id} was unreadable; using the previous copy')
    for key, default in new_store(user_id, email).items():
        data.setdefault(key, default)
    return data


def save_store(store):
    """Store the family's list, encrypted whole with the key the mail tokens
    use, keeping the previous good copy (also encrypted) beside it. When it
    cannot be encrypted nothing is written: the list holds quotes from her
    mail, so it is never stored in the clear."""
    import app_state
    uid = store.get('user_id')
    if not uid:
        raise ValueError('store has no user id')
    body = _encrypt(json.dumps(store, sort_keys=True, default=str))
    key = STORE_KEY.format(uid=uid)
    current = app_state.get(key)
    if current is not None:
        good = _valid_store(current)
        if good is not None:
            app_state.set(STORE_PREV_KEY.format(uid=uid),
                          current if not str(current).lstrip().startswith('{')
                          else _encrypt(json.dumps(good, sort_keys=True, default=str)))
    app_state.set(key, body)


def cache_put(user_id, m):
    """Keep an encrypted copy of one message. False (never raises) when the
    copy could not be made: the run goes on, and the original is fetched
    from Gmail next time instead."""
    try:
        import app_state
        app_state.set(CACHE_KEY.format(uid=user_id, mid=m['id']),
                      _encrypt(json.dumps(msg_to_json(m), default=str)))
        return True
    except Exception as e:
        _log(f'cache write skipped for {m.get("id")}: {type(e).__name__}')
        return False


def cache_get(user_id, mid, tz):
    try:
        import app_state
        raw = app_state.get(CACHE_KEY.format(uid=user_id, mid=mid))
        if raw is None:
            return None
        return msg_from_json(json.loads(_decrypt(raw)), tz)
    except Exception as e:
        _log(f'cache read skipped for {mid}: {type(e).__name__}')
        return None


def cache_delete(user_id, mid):
    try:
        import app_state
        app_state.delete(CACHE_KEY.format(uid=user_id, mid=mid))
    except Exception:
        pass


def prune_cache(store, as_of):
    """Drop originals no open item (or item closed in the last
    CACHE_KEEP_DAYS) points at. Returns how many were dropped."""
    keep = set()
    floor = (as_of.date() - timedelta(days=CACHE_KEEP_DAYS)).isoformat()
    for it in store.get('items', {}).values():
        if it.get('status') == 'open' or (it.get('closed_on') or '9999') >= floor:
            keep.update(it.get('sources') or [])
    dropped = 0
    for mid in list((store.get('cached') or {}).keys()):
        if mid not in keep:
            cache_delete(store.get('user_id'), mid)
            store['cached'].pop(mid, None)
            dropped += 1
    return dropped


def remember_cached(store, msgs, as_of):
    """Cache the originals behind every open (or recently closed) item that
    are not cached yet. Returns how many were cached."""
    want = set()
    floor = (as_of.date() - timedelta(days=CACHE_KEEP_DAYS)).isoformat()
    for it in store.get('items', {}).values():
        if it.get('status') == 'open' or (it.get('closed_on') or '9999') >= floor:
            want.update(it.get('sources') or [])
    n = 0
    for mid in want:
        m = msgs.get(mid)
        if m and mid not in store['cached'] and cache_put(store['user_id'], m):
            store['cached'][mid] = as_of.date().isoformat()
            n += 1
    return n


# ---------------------------------------------------------------------------
# When is an item over?
# ---------------------------------------------------------------------------

def fact_value(item, fld):
    return ((item.get('facts') or {}).get(fld) or {}).get('value')


def todo_due_day(item):
    """The last day a to-do can still be done: its deadline, or the day
    BEFORE it when the words say "before" ("before Nov 4" means Nov 3)."""
    dl = _day(fact_value(item, 'deadline'))
    if not dl:
        return None
    if item.get('deadline_type') == 'before':
        dl -= timedelta(days=1)
    return dl


def item_last_day(item):
    """The last day an item matters, or None when it has no day. When two
    emails disagree about a date (a recorded conflict), the later of the
    candidates counts, so a disagreement never makes an item look over."""
    conflicts = (item.get('flags') or {}).get('conflicts') or {}
    extra = [c.get('new') for f, c in conflicts.items() if f in ('start', 'end', 'deadline') and c]
    if item.get('kind') != 'event':
        due = todo_due_day(item)
        days = [due.isoformat()] if due else []
        days += [d for d in extra if d]
        if not days:
            return fact_value(item, 'start')
        return max(days)
    rep = fact_value(item, 'repeat') or {}
    if rep:
        return rep.get('until') or None
    days = [d for d in [fact_value(item, 'end') or fact_value(item, 'start')] + extra if d]
    return max(days) if days else None


# To-dos that stay owed however late they are: a fee, a form, a registration.
# Being overdue makes them LATE, never gone.
_OWED_KINDS = frozenset({'payment', 'form', 'registration'})


def todo_is_owed(item):
    return bool(title_kinds(item.get('title')) & _OWED_KINDS)


def item_late(item, today):
    """An open to-do whose last day has passed and that nobody has finished."""
    if item.get('kind') != 'todo':
        return False
    due = todo_due_day(item)
    return bool(due and due < today)


def item_over(item, today, items=None):
    """Code, not the reader's call. An event is over once its last day has
    passed. A to-do is NEVER over just because it is late when it is a
    payment, form or registration (it is shown as overdue until it is done);
    any other to-do (an RSVP, a thing to bring) is over once it is more than
    OVERDUE_TODO_DAYS past due and the event it belongs to, if any, is over."""
    last = item_last_day(item)
    if not last:
        return False
    if item.get('kind') != 'event':
        if todo_is_owed(item):
            return False
        if last >= (today - timedelta(days=OVERDUE_TODO_DAYS)).isoformat():
            return False
        eo = (items or {}).get(item.get('event_of') or '')
        if eo and eo.get('status') == 'open' and not item_over(eo, today):
            return False                     # its event is still ahead: the answer can still matter
        return True
    return last < today.isoformat()


def expire_over_items(store, today):
    """Mark items whose day has passed 'expired'. They stay in the store
    (and stay linkable for CLOSED_KEEP_DAYS); they are never offered to the
    reader as open. Returns how many."""
    n = 0
    items = store.get('items', {})
    for it in items.values():
        if it.get('status') == 'open' and item_over(it, today, items):
            it['status'] = 'expired'
            it['closed_on'] = today.isoformat()
            it.setdefault('history', []).append(
                {'on': today.isoformat(), 'action': 'expired'})
            n += 1
    return n


def closed_stale(store, today):
    """Drop expired/closed items that fell out of the linkable window and
    whose originals are long gone. Rows stay a long while (history); this
    only trims the very old. Returns how many were removed."""
    floor = (today - timedelta(days=CLOSED_KEEP_DAYS * 3)).isoformat()
    gone = [k for k, it in store['items'].items()
            if it.get('status') != 'open' and (it.get('closed_on') or '9999') < floor]
    for k in gone:
        store['items'].pop(k, None)
    return len(gone)


# ---------------------------------------------------------------------------
# The bundle the reader reads
# ---------------------------------------------------------------------------

def calendar_strip(as_of):
    d0 = as_of.date()
    return ' | '.join(
        f"{(d0 + timedelta(days=i)).strftime('%a %b %-d')}={(d0 + timedelta(days=i)).isoformat()}"
        for i in range(0, STRIP_DAYS))


def _fact_line(f, mlabel):
    if not f or f.get('value') in (None, ''):
        return None
    q = f.get('quote') or ''
    mid = f.get('msg_id')
    lab = mlabel.get(mid) or '(email not shown)'
    return f"{f['value']} (\"{q[:160]}\", {lab})"


def _excerpts(text, quotes, radius=600):
    """The stretches of `text` around the given quotes, for a long source
    that only needs its supporting sentences re-read."""
    low = norm(text)
    spans = []
    for q in quotes:
        nq = norm(q)
        at = low.find(nq) if nq else -1
        if at >= 0:
            spans.append((max(0, at - radius), min(len(low), at + len(nq) + radius)))
    if not spans:
        return text[:radius * 2]
    # Map normalized offsets back approximately: normalization only
    # collapses whitespace, so work on a whitespace-collapsed copy.
    flat = re.sub(r'\s+', ' ', text)
    out, last = [], -1
    for a, b in sorted(spans):
        a, b = min(a, len(flat)), min(b, len(flat))
        if a <= last:
            a = last
        if b > a:
            out.append(flat[a:b])
            last = b
    return ' [...] '.join(out) + ' [rest of the email not shown]'


def build_bundle(store, corpus, new_ids, as_of, ctx, parent_lines=(), cold=False,
                 level=0):
    """The reader's whole input: rules, today, the calendar strip, the kids,
    the open-items index (each fact with its supporting words), recently
    closed items, and the messages (new mail, earlier messages of the same
    threads, the originals behind open items), each headed with its Sent
    time. Returns (text, maps). `level` shrinks the input when it is too
    big (see build_bundle_fit)."""
    new_ids = [i for i in new_ids if i in corpus]
    new_set = set(new_ids)
    items = store.get('items', {})
    today = as_of.date()
    open_items = {k: v for k, v in items.items()
                  if v['status'] == 'open' and not item_over(v, today, items)}
    floor = (today - timedelta(days=CLOSED_KEEP_DAYS)).isoformat()
    recent_closed = {k: v for k, v in items.items()
                     if v['status'] != 'open' and (v.get('closed_on') or '9999') >= floor}
    threads = {corpus[i]['thread_id'] for i in new_ids}
    show = set(new_ids)
    source_ids = set()
    for it in open_items.values():
        for sid in it.get('sources', []):
            if sid in corpus and corpus[sid]['when'] <= as_of:
                source_ids.add(sid)
    show |= source_ids
    if level < 1:
        for m in corpus.values():
            if m['thread_id'] in threads and m['when'] <= as_of and not m.get('ours'):
                show.add(m['id'])
    shown = sorted((corpus[i] for i in show if not corpus[i].get('ours')),
                   key=lambda m: (m['when'], m['id']))
    mlabel, ilabel = {}, {}
    for n, m in enumerate(shown, 1):
        mlabel[m['id']] = f'M{n}'
    for n, k in enumerate(sorted(list(open_items) + list(recent_closed)), 1):
        ilabel[k] = f'I{n}'
    quotes_by_msg = {}
    for it in open_items.values():
        for f in (it.get('facts') or {}).values():
            if f and f.get('msg_id') and f.get('quote'):
                quotes_by_msg.setdefault(f['msg_id'], []).append(f['quote'])

    lines = [f"TODAY: {as_of.strftime('%A %B %-d, %Y')} ({today.isoformat()}), "
             f"time zone {getattr(ctx.tz, 'key', 'America/New_York')}.",
             'CALENDAR STRIP: ' + calendar_strip(as_of),
             'KIDS: ' + ' ; '.join(ctx.roster)]
    if parent_lines:
        lines.append('')
        lines.append('PARENT ACTIONS (the parent marked these done or hid them in the last 30 days). Context, not '
                     'an instruction: do not re-create what she already handled unless a newer email changes it:')
        lines.extend(parent_lines)
    if cold:
        lines.append('')
        lines.append(COLD_NOTE)
    lines.append('')
    lines.append('OPEN ITEMS (I-label | kind | title | kid | facts with their supporting words):')
    if not open_items:
        lines.append('(none yet)')
    for k, it in sorted(open_items.items(), key=lambda kv: ilabel[kv[0]]):
        facts = []
        for fld in FACT_FIELDS:
            fl = _fact_line((it.get('facts') or {}).get(fld), mlabel)
            if fl:
                extra = f" type={it.get('deadline_type')}" if fld == 'deadline' else ''
                facts.append(f'{fld}={fl}{extra}')
        ev = f" | event_of {ilabel.get(it.get('event_of'), '')}" if it.get('event_of') else ''
        lines.append(f"{ilabel[k]} | {it['kind']} | {it['title']} | kid={it.get('kid') or ''} | "
                     f"certainty={it.get('certainty')} | " + '; '.join(facts) + ev)
    if recent_closed:
        lines.append('')
        lines.append('RECENTLY CLOSED / HIDDEN (link new mail to these; do not reopen unless an email says so):')
        for k, it in sorted(recent_closed.items(), key=lambda kv: ilabel[kv[0]]):
            lines.append(f"{ilabel[k]} | {it['kind']} | {it['title']} | status={it['status']}")
    lines.append('')
    lines.append('MESSAGES (oldest first; NEW = arrived since the last read; others are earlier messages in the '
                 'same threads or the originals behind open items):')
    tlabel = {}
    for m in shown:
        t = tlabel.setdefault(m['thread_id'], f'T{len(tlabel) + 1}')
        tag = 'NEW' if m['id'] in new_set else 'earlier'
        body = m['body']
        if is_bulk(m, ctx, store.get('senders')):
            body = body[:BULK_CAP] + '\n[bulk mail, shortened]'
        elif level >= 2 and m['id'] not in new_set and m['id'] in quotes_by_msg:
            body = _excerpts(body, quotes_by_msg[m['id']])
        sent = m['when'].strftime('%a %Y-%m-%d %-I:%M %p')
        lines.append(f"\n===== {mlabel[m['id']]} [{tag}] | thread {t} | Sent {sent} "
                     f"{getattr(ctx.tz, 'key', '')} | From: {m.get('from', '')} | "
                     f"Subject: {m.get('subject', '')} | attachments: {m.get('attachments', 'none')}\n{body}")
    rules = RULES.replace('{KID_ENUM}', kid_enum(ctx.names))
    text = (rules + '\n\n' + '\n'.join(lines) + '\n\nNEW messages needing a decision: '
            + ', '.join(mlabel[i] for i in sorted(new_ids, key=lambda i: corpus[i]['when'])
                        if i in mlabel) + '\n')
    maps = {'m': {v: k for k, v in mlabel.items()},
            'i': {v: k for k, v in ilabel.items()},
            'new': [i for i in sorted(new_ids, key=lambda i: corpus[i]['when']) if i in mlabel],
            'as_of': as_of.isoformat(), 'shown': len(shown), 'level': level,
            'open_items': len(open_items)}
    return text, maps


def build_bundle_fit(store, corpus, new_ids, as_of, ctx, parent_lines=(), cold=False,
                     budget=PROMPT_CHAR_BUDGET):
    """build_bundle, shrunk until it fits: first drop earlier thread-mates
    that are not sources, then re-read only the sentences behind each fact
    of an old source, then (last) leave the NEWEST new mail for the next
    run -- it stays after the cursor, so the next run reads it."""
    ordered = sorted((i for i in new_ids if i in corpus), key=lambda i: corpus[i]['when'])
    for level in (0, 1, 2):
        text, maps = build_bundle(store, corpus, ordered, as_of, ctx, parent_lines, cold, level)
        if len(text) <= budget:
            return text, maps
    keep = list(ordered)
    while len(keep) > 1:
        keep = keep[:-max(1, len(keep) // 10)]      # leave the newest tenth
        text, maps = build_bundle(store, corpus, keep, as_of, ctx, parent_lines, cold, 2)
        if len(text) <= budget:
            maps['deferred_new'] = [i for i in ordered if i not in set(keep)]
            return text, maps
    maps['deferred_new'] = []
    return text, maps


# ---------------------------------------------------------------------------
# Code checks: verify, never rewrite
# ---------------------------------------------------------------------------

WD = {'mon': 0, 'tue': 1, 'wed': 2, 'thu': 3, 'fri': 4, 'sat': 5, 'sun': 6}
CUE = re.compile(r'\b(due|by|before|deadline|no later than|until|closes?|rsvp|register|'
                 r'registration|pay|payment|return|reply|respond|submit|sign[- ]?up|ends?)\b', re.I)
MOVE_WORDS = re.compile(
    r'\b(moved?|moving|reschedul\w*|postpon\w*|new (?:date|time|day|location|place|venue)|'
    r'instead of|will now|now (?:be|on|at|will)|changed? to|has changed|updated)\b', re.I)
_PROPOSAL_RE = re.compile(
    r"\b(could we|can we|should we|shall we|how about|what about|would (?:it|you|that)|"
    r"do you want|are you free|is it ok|would it be ok|works for you)\b", re.I)
_FIELD_LINE = re.compile(r'^\s*>*\s*(from|sent|date|to|subject|cc):', re.I)
_ORIGINAL_MSG_RE = re.compile(r'^\s*-{2,}\s*original message\s*-{2,}', re.I | re.M)
_UNDERSCORE_RULE_RE = re.compile(r'^[ \t]*_{4,}[ \t]*$', re.M)
_FWD_MARK_RE = re.compile(r'forwarded message|begin forwarded message')
_FWD_DATE_RE = re.compile(r'\b(?:date|sent):\s*(.{6,60}?)\s+(?:subject|to|from|cc|reply-to):')
_FWD_FORMATS = ('%a, %b %d, %Y %I:%M %p', '%A, %B %d, %Y %I:%M %p', '%a, %b %d, %Y, %I:%M %p',
                '%b %d, %Y %I:%M %p', '%B %d, %Y %I:%M %p', '%a, %d %b %Y %H:%M:%S %z',
                '%a %b %d %Y %I:%M %p', '%m/%d/%Y %I:%M %p')
_FWD_SUBJECT_RE = re.compile(r'^\s*(?:fw|fwd)\s*:', re.I)
_FROM_EMAIL_LINE_RE = re.compile(r'^\s*>*\s*from:[^\n]*@', re.I)


def _is_reply_subject(subject):
    return bool(re.match(r'^\s*re\s*:', str(subject or ''), re.I))


def _is_forward_subject(subject):
    return bool(_FWD_SUBJECT_RE.search(str(subject or '')))


def _quoted_cut(body, subject=''):
    """Offset in `body` where quoted reply text starts, or None. A cut is
    the first of: a real "On <date or email> ... wrote:" attribution,
    "-----Original Message-----", or a reply header block: three or more
    consecutive From:/Sent:/To:/Subject:/Date:/Cc: lines whose From: line
    holds an email address (a bare underscore rule counts only when such a
    From: line follows it). Nothing in the appended attachment text is ever a
    cut (a memo's To:/From:/Date: lines are the attachment's own words), and
    the header block of a forward ("Forwarded message" marker, or an FW:/Fwd:
    subject) is a valid source, not a cut."""
    try:
        import attachment_text
        att = attachment_text.marker_index(body)
    except Exception:
        att = -1
    head = body if att < 0 else body[:att]
    cuts = [h for h, _e in _attribution_spans(head)[:1]]
    m = _ORIGINAL_MSG_RE.search(head)
    if m:
        cuts.append(m.start())
    forward_subject = _is_forward_subject(subject)
    lines, offset = [], 0
    for line in head.splitlines(True):
        lines.append((offset, line))
        offset += len(line)

    def _forward_before(pos):
        return forward_subject or bool(_FWD_MARK_RE.search(norm(head[max(0, pos - 300):pos])))

    subj = str(subject or '')
    body_start = len(subj) + 1 if head.startswith(subj) and subj else 0
    run, run_start, has_from, names = 0, 0, False, set()
    for i, (off, line) in enumerate(lines):
        fm = _FIELD_LINE.search(line)
        if fm:
            if run == 0:
                run_start, has_from, names = off, False, set()
            run += 1
            names.add(fm.group(1).lower())
            has_from = has_from or bool(_FROM_EMAIL_LINE_RE.search(line))
            if run >= 3 and not _forward_before(run_start):
                # A reply header names its sender by email address; an Exchange
                # one may show only a display name ("From: Smith, Jane"), so a
                # full From/Sent-or-Date/Subject block counts too, but only in
                # an RE: reply or after the message's own fresh words (a memo's
                # block at the very start of a body is the memo's own).
                full = 'from' in names and 'subject' in names and bool(names & {'sent', 'date'})
                fresh_before = bool(head[body_start:run_start].strip())
                if has_from or (full and (_is_reply_subject(subj) or fresh_before)):
                    cuts.append(run_start)
                    break
        elif line.strip():
            run = 0
    for hit in _UNDERSCORE_RULE_RE.finditer(head):
        nxt = next((ln for off, ln in lines if off > hit.start() and ln.strip()), '')
        if _FROM_EMAIL_LINE_RE.search(nxt) and not _forward_before(hit.start()):
            cuts.append(hit.start())
            break
    return min(cuts) if cuts else None


def quote_ok(q, m):
    """The quote is in the cited message, and not only inside a reply or
    forward header line ("On ... wrote:", "From:", "Sent:", "Date:")."""
    if not q or not m:
        return False, 'no quote or message'
    nq = norm(q)
    if not nq:
        return False, 'no quote or message'
    if nq not in norm(msg_text(m)):
        return False, 'quote not in message'
    full = msg_text(m)
    for a0, b0 in reversed(_attribution_spans(full)):
        full = full[:a0] + ' ' + full[b0:]
    lines = full.splitlines()
    keep = []
    for i, line in enumerate(lines):
        if _FIELD_LINE.search(line):
            near = lines[max(0, i - 3): i + 4]
            if sum(1 for x in near if _FIELD_LINE.search(x)) >= 3:   # an email header block
                continue
        keep.append(line)
    if nq not in norm('\n'.join(keep)):
        return False, 'quote sits in a reply/forward header'
    return True, ''


def in_quoted_block(q, m):
    """True when every occurrence of the quote sits in quoted reply text
    (a "> ..." line, or anything after an "On <date> ... wrote:" line, an
    Outlook header block or an underscore rule)."""
    body = msg_text(m)
    cut = _quoted_cut(body, m.get('subject'))
    head = body[:cut] if cut is not None else body
    if cut is not None:
        # The appended attachment text is the attachment's own words, even
        # when the reply it rides on has a quoted tail above it.
        try:
            import attachment_text
            att = attachment_text.marker_index(body)
        except Exception:
            att = -1
        if att > cut:
            head = head + '\n' + body[att:]
    fresh = '\n'.join(l for l in head.splitlines() if not l.lstrip().startswith('>'))
    return norm(q) not in norm(fresh)


def _flat_raw(text):
    t = (text or '').replace('’', "'").replace('‘', "'").replace('“', '"')
    return t.replace('”', '"').replace('–', '-').replace('—', '-').replace('\xa0', ' ')


def _sentence_bounds(q, m):
    """(raw text, start, end) of the sentence that holds the quote, or None."""
    raw = _flat_raw(msg_text(m))
    words = [re.escape(w) for w in _flat_raw(q).split()]
    if not words:
        return None
    hit = re.search(r'\s+'.join(words), raw, re.I)
    if not hit:
        return None
    start = max(raw.rfind(c, 0, hit.start()) for c in '.!?\n')
    ends = [raw.find(c, hit.end()) for c in '.!?\n']
    ends = [e for e in ends if e >= 0]
    end = min(ends) if ends else len(raw) - 1
    return raw, start, end


def sentence_around(q, m):
    """The sentence of the message that holds the quote (bounded by . ! ?
    or a line break), or '' when it cannot be located."""
    b = _sentence_bounds(q, m)
    if not b:
        return ''
    raw, start, end = b
    return raw[start + 1:end + 1]


def statement_around(q, m):
    """The whole statement the quote sits in: its full sentence, and, when
    that sentence is only a word or two ("Yes."), the sentence after it,
    which may take the answer back ("I need to check our plans"). A quote is
    judged by this, never by the excerpt alone."""
    b = _sentence_bounds(q, m)
    if not b:
        return ''
    raw, start, end = b
    sent = raw[start + 1:end + 1]
    if len(re.findall(r'\w+', sent)) <= 3 and end + 1 < len(raw):
        # the next sentence, past any line break between the two
        at = end + 1
        while at < len(raw) and raw[at].isspace():
            at += 1
        nxt = [raw.find(c, at) for c in '.!?\n']
        nxt = [e for e in nxt if e >= 0]
        sent += raw[end + 1:(min(nxt) + 1) if nxt else len(raw)]
    return sent


REPLY_HEAD_CHARS = 20000


def _reply_head_full(m):
    """The fresh words of a message, flattened, with no cap."""
    body = msg_text(m)
    cut = _quoted_cut(body, m.get('subject'))
    head = body[:cut] if cut is not None else body
    try:
        import attachment_text
        att = attachment_text.marker_index(head)
    except Exception:
        att = -1
    if att >= 0:
        head = head[:att]
    head = '\n'.join(l for l in head.splitlines() if not l.lstrip().startswith('>'))
    return _flat_raw(head)


def reply_head(m, cap=REPLY_HEAD_CHARS):
    """The fresh words of a message: everything above its quoted reply text
    (and above any appended attachment text), without "> " lines, flattened.
    This is the WHOLE reply a short answer sits in; it is cut only at a cap
    far above any real reply, and `reply_head_complete` says when it was."""
    return _reply_head_full(m)[:cap]


def reply_head_complete(m, cap=REPLY_HEAD_CHARS):
    """False when the fresh text is longer than `cap`: part of the reply was
    not read, so nothing may be completed on the strength of what was."""
    return len(_reply_head_full(m)) <= cap


def quote_in_question(q, m):
    """A question or a proposal ("could we do the 9th?") never supplies a
    date, time or place: the quote's sentence ends in a question mark or
    opens like a proposal."""
    if q.strip().endswith('?'):
        return True
    sentence = sentence_around(q, m)
    if not sentence:
        return False
    return sentence.rstrip().endswith('?') or bool(_PROPOSAL_RE.search(sentence))


def _parse_fwd_date(text, tz):
    s = re.sub(r'\bat\b', '', text.strip(), flags=re.I)
    s = re.sub(r'\s+', ' ', s).replace(' ,', ',')
    try:
        from email.utils import parsedate_to_datetime
        dt = parsedate_to_datetime(s)
        if dt is not None:
            return dt if dt.tzinfo else dt.replace(tzinfo=tz)
    except Exception:
        pass
    for fmt in _FWD_FORMATS:
        try:
            dt = datetime.strptime(s, fmt)
            return dt if dt.tzinfo else dt.replace(tzinfo=tz)
        except ValueError:
            continue
    return None


def forwarded_origin(q, m, tz):
    """(origin time, inside_forward). A quote inside a "Forwarded message"
    block is as old as the forwarded original's own Date. origin is None
    when the block's date cannot be read; inside_forward False when the
    quote is the message's own words."""
    nt = norm(msg_text(m))
    nq = norm(q)
    at = nt.find(nq)
    if at < 0:
        return None, False
    marks = [mk.end() for mk in _FWD_MARK_RE.finditer(nt[:at])]
    if not marks and _is_forward_subject(m.get('subject')):
        # Outlook's "FW:" has no marker line; its header block starts at the
        # last "from:" before the quote.
        marks = [mk.start() for mk in re.finditer(r'\bfrom:', nt[:at])][-1:]
    if not marks:
        return None, False
    window = nt[marks[-1]:marks[-1] + 700]
    hit = _FWD_DATE_RE.search(window)
    if not hit:
        return None, True
    return _parse_fwd_date(hit.group(1), tz), True


def minutes(value):
    got = sl._clock_minutes(value)
    return next(iter(got)) if got else None


def derive_deadline_type(quote):
    """by / before / on, copied from the quote's own words, or None."""
    q = norm(quote)
    if re.search(r'\b(before|prior to)\b', q):
        return 'before'
    if re.search(r'\b(by|due|no later than|until|deadline)\b', q):
        return 'by'
    if re.search(r'\bon\b', q):
        return 'on'
    return None


# ---------------------------------------------------------------------------
# Printed wording: a title or a note never carries a date, time, amount or
# deadline phrase that is not a verified fact of the item. The reader writes
# titles and notes in its own words; only the facts are checked against
# quotes, so anything factual in the wording must match them or it goes.
# ---------------------------------------------------------------------------

_MONTHS_RE = (r'(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|'
              r'sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)')
_MONTH_NUM = {'jan': 1, 'feb': 2, 'mar': 3, 'apr': 4, 'may': 5, 'jun': 6, 'jul': 7, 'aug': 8,
              'sep': 9, 'oct': 10, 'nov': 11, 'dec': 12}
_WEEKDAY_NAME_RE = (r'(?:mon|tues?|wed(?:nes)?|thu(?:rs?)?|fri|sat(?:ur)?|sun)(?:day)?')
_DATE_TOKEN_RE = re.compile(
    r'(?:\b' + _WEEKDAY_NAME_RE + r'\.?,?\s+)?'
    r'(?:\b(?P<mon>' + _MONTHS_RE + r')\.?\s+(?P<d1>\d{1,2})(?:st|nd|rd|th)?'
    r'(?:\s*[-\u2013]\s*(?P<d2>\d{1,2})(?:st|nd|rd|th)?)?(?:,?\s+(?:19|20)\d{2})?\b'
    r'|\b(?P<n1>\d{1,2})/(?P<n2>\d{1,2})(?:/\d{2,4})?\b'
    r'|\b(?P<iso>\d{4}-\d{2}-\d{2})\b)', re.I)
_TIME_TOKEN_RE = re.compile(
    r'\b(?:\d{1,2}(?::\d{2})?\s*(?:[-\u2013]|to)\s*)?\d{1,2}(?::\d{2})?\s*[ap]\.?m\b\.?'
    r'|\b\d{1,2}:\d{2}\b|\bnoon\b|\bmidnight\b', re.I)
# "by the 20th", "on the 9th": a day of the month, only after a date word, and
# never "6th birthday", "2nd grade" or "3rd floor".
_ORDINAL_DAY_RE = re.compile(
    r'\b(?:by|on|before|until|through|due)\s+(?:the\s+)?(?P<d>\d{1,2})(?:st|nd|rd|th)\b'
    r'(?!\s+(?:grade|birthday|floor|anniversary|annual|year|time|place|graders?))', re.I)
_AMOUNT_TOKEN_RE = re.compile(r'\$\s?\d[\d,]*(?:\.\d{1,2})?')
_RELATIVE_DAY_RE = re.compile(
    r'\b(?:today|tonight|tomorrow|this (?:weekend|week|morning|afternoon|evening)|'
    r'next (?:week|weekend|month|' + _WEEKDAY_NAME_RE + r'))\b', re.I)
_DEADLINE_PHRASE_RE = re.compile(
    r'\b(?:(?:due(?:\s+(?:on|by))?|deadline|no later than|by|before|until)\s+(?:next\s+|this\s+)?'
    + _WEEKDAY_NAME_RE + r's?|due(?:\s+(?:on|by))?|deadline|no later than|by (?:end of day|eod|noon))\b', re.I)
_CONNECTOR_BEFORE_RE = re.compile(
    r'(?:\b(?:on|by|before|due(?:\s+on|\s+by)?|until|through|from|at|no later than|deadline)\b[\s:,-]*)+$', re.I)


def _md_set(token_match):
    g = token_match.groupdict()
    if g.get('mon'):
        mon = _MONTH_NUM.get(g['mon'][:3].lower())
        d1 = int(g['d1'])
        d2 = int(g['d2']) if g.get('d2') else d1
        if d2 < d1:
            d2 = d1
        return {(mon, d) for d in range(d1, min(d2, 31) + 1)}
    if g.get('n1'):
        return {(int(g['n1']), int(g['n2']))}
    if g.get('iso'):
        return {(int(g['iso'][5:7]), int(g['iso'][8:10]))}
    return set()


def verified_wording_facts(facts, deadline_type=None):
    """What a title or note may state, from the item's verified facts."""
    facts = facts or {}
    days, mins, quotes = set(), set(), []
    last_action = None
    for fld in ('start', 'end', 'deadline'):
        rec = facts.get(fld) or {}
        d = _day(rec.get('value'))
        if d:
            days.add((d.month, d.day))
            quotes.append(rec.get('quote') or '')
            if fld == 'deadline':
                last_action = d
    start, end = _day((facts.get('start') or {}).get('value')), _day((facts.get('end') or {}).get('value'))
    if start and end and start < end:
        cur = start
        while cur <= end and len(days) < 400:
            days.add((cur.month, cur.day))
            cur += timedelta(days=1)
    if last_action and deadline_type == 'before':
        prev = last_action - timedelta(days=1)
        days.add((prev.month, prev.day))
    rep = (facts.get('repeat') or {}).get('value') or {}
    for k in ('from', 'until'):
        d = _day(rep.get(k)) if isinstance(rep, dict) else None
        if d:
            days.add((d.month, d.day))
    t = (facts.get('time') or {}).get('value')
    if t:
        mins = set(sl._clock_minutes(str(t)))
    for rec in facts.values():
        if rec:
            quotes.append(rec.get('quote') or '')
    return {'days': days, 'mins': mins, 'quotes': norm(' '.join(quotes)),
            'has_deadline': bool(last_action),
            'deadline_weekday': (last_action.weekday() if last_action else None)}


def _unverified_tokens(text, vf):
    """[(start, end, kind)] of every date, time, amount, relative-day or
    deadline phrase in `text` that the verified facts do not state."""
    out = []
    for m in _DATE_TOKEN_RE.finditer(text):
        got = _md_set(m)
        if got and not got <= vf['days']:
            out.append((m.start(), m.end(), 'date'))
    for m in _ORDINAL_DAY_RE.finditer(text):
        if int(m.group('d')) not in {d for _m, d in vf['days']}:
            out.append((m.start(), m.end(), 'date'))
    for m in _TIME_TOKEN_RE.finditer(text):
        tok = m.group(0)
        got = set(sl._clock_minutes(tok))
        if tok.lower().strip('. ') in ('noon', 'midnight'):
            got = {720} if 'noon' in tok.lower() else {0}
        if not got or not got <= vf['mins']:
            if not got and re.fullmatch(r'\d{1,2}:\d{2}', tok.strip()):
                h, mm = tok.strip().split(':')
                got = {(int(h) % 12) * 60 + int(mm), (int(h) % 12) * 60 + int(mm) + 720}
                if got & vf['mins']:
                    continue
            out.append((m.start(), m.end(), 'time'))
    for m in _AMOUNT_TOKEN_RE.finditer(text):
        if norm(m.group(0)) not in vf['quotes'] and norm(m.group(0).replace(' ', '')) not in vf['quotes']:
            out.append((m.start(), m.end(), 'amount'))
    for m in _RELATIVE_DAY_RE.finditer(text):
        out.append((m.start(), m.end(), 'relative'))
    for m in _DEADLINE_PHRASE_RE.finditer(text):
        if vf['has_deadline']:
            wd = re.search(_WEEKDAY_NAME_RE, m.group(0), re.I)
            if not wd:
                continue                      # "due" / "deadline" with a verified deadline: the date tokens are checked
            if vf['deadline_weekday'] is not None and \
                    WD.get(wd.group(0).lower()[:3]) == vf['deadline_weekday']:
                continue
        out.append((m.start(), m.end(), 'deadline'))
    return sorted(out)


def _tidy(text):
    text = re.sub(r'\(\s*\)', '', text)
    text = re.sub(r'\s+([,.;:!?])', r'\1', text)
    text = re.sub(r'([,;:])\s*([,.;:!?])', r'\2', text)
    text = re.sub(r'\s{2,}', ' ', text)
    return text.strip(' ,;:-\u2013\u2014')


def scrub_title(title, facts, deadline_type=None):
    """The title with every date, time, amount or deadline phrase the
    verified facts do not state taken out. Returns (title, removed_kinds)."""
    title = str(title or '')
    vf = verified_wording_facts(facts, deadline_type)
    bad = _unverified_tokens(title, vf)
    if not bad:
        return title, []
    merged = []
    for a, b, kind in bad:                      # overlapping tokens are one cut
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(b, merged[-1][1]), merged[-1][2])
        else:
            merged.append((a, b, kind))
    out, pos, kinds = [], 0, [k for _a, _b, k in bad]
    for a, b, _kind in merged:
        out.append(_CONNECTOR_BEFORE_RE.sub('', title[pos:a]))
        pos = b
    out.append(title[pos:])
    cleaned = _tidy(''.join(out))
    return (cleaned if len(re.findall(r'[A-Za-z]', cleaned)) >= 3 else 'Item to check'), kinds


def scrub_note(note, facts, deadline_type=None):
    """The note with every sentence that states a date, time, amount or
    deadline the verified facts do not state taken out whole."""
    note = str(note or '')
    if not note.strip():
        return '', []
    vf = verified_wording_facts(facts, deadline_type)
    kept, kinds = [], []
    for sent in re.split(r'(?<=[.!?])\s+', note.strip()):
        bad = _unverified_tokens(sent, vf)
        if bad:
            kinds.extend(k for _a, _b, k in bad)
            continue
        kept.append(sent)
    return ' '.join(kept).strip(), kinds


def _utc(dt):
    return dt.astimezone(timezone.utc).isoformat()


_BARE_CLOCK_RE = re.compile(
    r'(?<![\d:])(\d{1,2}):(\d{2})(?![\d:])(?!\s*[ap]\.?\s*m\b)'
    r'(?!\s*(?:-|\u2013|\u2014|to|until)\s*\d{1,2}(?::\d{2})?\s*[ap]\.?\s*m\b)', re.I)
# Whole weekday tokens, from a fixed table: nothing the model wrote is ever
# put into a pattern.
_WEEKDAY_TOKEN = {
    'mon': r'\b(?:mon|monday)s?\b', 'tue': r'\b(?:tue|tues|tuesday)s?\b',
    'wed': r'\b(?:wed|weds|wednesday)s?\b', 'thu': r'\b(?:thu|thur|thurs|thursday)s?\b',
    'fri': r'\b(?:fri|friday)s?\b', 'sat': r'\b(?:sat|saturday)s?\b',
    'sun': r'\b(?:sun|sunday)s?\b'}
# A cue that makes the date right after it a deadline ("RSVP by Oct 14",
# "due Friday"): at most two words may sit between the cue and the date.
_DEADLINE_LEAD_RE = re.compile(
    r'\b(?:by|due|rsvp|deadline|no later than)\b(?:\W+\w+){0,2}\W*$', re.I)


def _repeat_weekdays(raw):
    """The schedule's weekdays as 3-letter keys of the fixed table, in order,
    no repeats. Empty (a refusal) for a missing list, a non-list, or any
    entry that is not a weekday."""
    if not isinstance(raw, list) or not raw:
        return []
    out = []
    for w in raw:
        key = str(w).strip().lower()[:3] if isinstance(w, str) else ''
        if key not in _WEEKDAY_TOKEN:
            return []
        if key not in out:
            out.append(key)
    return out


def _date_spans(qr, anchor):
    """Every place the quote writes a day: [(start, end, iso)], in order.
    Plain dates come from the date reader; relative words and bare weekdays
    only where they do not overlap one."""
    spans = []
    for hit in date_reader.find_dates(qr, anchor=anchor):
        if hit.get('date'):
            spans.append((hit['start'], hit['start'] + len(hit['raw']), hit['date'][:10]))
    for rx in sl._REL_PHRASES + (sl._BARE_WEEKDAY_RE,):
        for hit in rx.finditer(qr):
            if any(a < hit.end() and hit.start() < b for a, b, _d in spans):
                continue
            got = sl.quote_dates(hit.group(0), anchor)
            if len(got) == 1:
                spans.append((hit.start(), hit.end(), next(iter(got))))
    spans.sort()
    # A weekday written right before its date ("Wed Nov 4") is part of that
    # date, not a second day.
    merged = []
    for i, (a, b, d) in enumerate(spans):
        nxt = spans[i + 1] if i + 1 < len(spans) else None
        if nxt and sl._BARE_WEEKDAY_RE.fullmatch(qr[a:b]) and re.fullmatch(r'[\s,.]*', qr[b:nxt[0]]):
            continue
        merged.append((a, b, d))
    return merged


def _only_as_deadline(qr, value, anchor):
    """True when every place the quote writes `value` is governed by a
    deadline cue ("RSVP by Oct 14" is a to-do's deadline, never the event's
    day). A date the quote writes in a range or by a relative word that
    cannot be placed is left alone."""
    spans = _date_spans(qr, anchor)
    mine = [(a, b) for a, b, d in spans if d == value]
    if not mine:
        return False
    prev_end = 0
    governed = 0
    for a, b, d in spans:
        if d == value:
            seg = re.split(r'[.!?;\n]', qr[prev_end:a])[-1]
            if _DEADLINE_LEAD_RE.search(seg[-60:]):
                governed += 1
        prev_end = b
    return governed == len(mine)


# A cue that makes the date right after it a DEADLINE: "by", "before", "due",
# "until", "no later than", "RSVP by", "deadline is", "closes". Up to three
# words may sit between the cue and the date.
_DEADLINE_ROLE_BEFORE_RE = re.compile(
    r'\b(?:by|before|prior to|due|until|till|no later than|rsvp|deadline|closes?|closing|'
    r'on or before|expires?|submit\w*|return\w*)\b(?:\W+\w+){0,3}\W*$', re.I)
# ... or a word right AFTER the date that calls it one: "Nov 4 is the deadline".
_DEADLINE_ROLE_AFTER_RE = re.compile(r'^\W*(?:\w+\W+){0,3}?(?:deadline|due)\b', re.I)
_CLAUSE_BREAK_RE = re.compile(r'[.!?;\n]|,\s*(?:and|but|so|then)\b|\s[-\u2013\u2014]\s')
# ---------------------------------------------------------------------------
# What kind of obligation is a to-do, and what kind does a sentence settle?
# A form receipt cannot close a payment; an RSVP reply cannot close a form.
# ---------------------------------------------------------------------------

_TITLE_KIND_RES = (
    ('rsvp', re.compile(r"\b(?:rsvp\w*|repl(?:y|ies)|respond\w*|confirm attendance|let (?:\w+ ){0,2}know)\b", re.I)),
    ('payment', re.compile(r"\b(?:pay|payments?|fees?|tuition|dues|balance|invoice|venmo|deposit|cost)\b|\$\s?\d", re.I)),
    ('form', re.compile(r"\b(?:forms?|slips?|waivers?|permission|consent|paperwork|packet|sign(?!\s?-?up)\w*|"
                        r"medical|physical|submit\w*|fill(?:ing)?)\b", re.I)),
    ('registration', re.compile(r"\b(?:register\w*|registration|sign\s?-?\s?ups?|signups?|enrol\w*|book\w*|reserv\w*|"
                                r"appl(?:y|ication)|order\w*)\b", re.I)))
_EVIDENCE_KIND_RES = (
    ('rsvp', re.compile(r"\b(?:rsvp\w*|repl(?:y|ied|ies)|respon(?:d|ded|se|ses)|attend\w*|coming|come|be there|"
                        r"count (?:us|me) in|can'?t make it|unable to|decline\w*|regret|we'?d love|yes)\b", re.I)),
    ('payment', re.compile(r"\b(?:pay|paid|payments?|fees?|tuition|dues|balance|invoice|venmo|deposit|charged?|cost)\b|\$\s?\d", re.I)),
    ('form', re.compile(r"\b(?:forms?|slips?|waivers?|permission|consent|paperwork|packet|signed|medical|physical)\b", re.I)),
    ('registration', re.compile(r"\b(?:register\w*|registration|sign\s?-?\s?(?:ed )?ups?|signed up|signups?|enrol\w*|"
                                r"booked|reserv\w*|spots?|waitlist\w*|sold out|at capacity|(?:is|are|now|already) full|"
                                r"filled|orders?|ordered|appl(?:y|ied|ication))\b", re.I)))


def title_kinds(title):
    """The kinds of obligation a to-do's title names (rsvp / payment / form /
    registration); empty when it names none ("Bring snacks")."""
    t = str(title or '')
    return {k for k, rx in _TITLE_KIND_RES if rx.search(t)}


def evidence_kinds(text):
    """The kinds of obligation the words themselves speak of."""
    t = str(text or '')
    return {k for k, rx in _EVIDENCE_KIND_RES if rx.search(t)}


def _absolute_spans(qr, anchor):
    """Every calendar date the text writes in full ("Nov 14", "Nov 14, 2027",
    "11/14"): [(start, end, iso)] with the year resolved. A relative word or a
    bare weekday is not a calendar date and is left out."""
    out = []
    try:
        hits = date_reader.find_dates(qr, anchor=anchor)
    except Exception:
        hits = []
    for hit in hits:
        if hit.get('date'):
            out.append((hit['start'], hit['start'] + len(hit['raw']), hit['date'][:10]))
    return sorted(out)


# "by", "before", "due", "until" ... right before a date, a weekday between
# them and the date allowed ("by Wed, Nov 4", "due on Nov 4").
_DATE_CUE_BEFORE_RE = re.compile(
    r'\b(?:by|before|prior to|due|until|till|no later than|on or before|deadline(?: is)?|closes?|closing|'
    r'expires?|rsvp by|rsvp(?: date)?\s*:)\s*(?:on\s+)?(?:(?:mon|tue|wed|thu|fri|sat|sun)\w*\.?,?\s*)?$', re.I)
_DATE_CUE_AFTER_RE = re.compile(r'^\W*(?:is\s+)?(?:the\s+)?(?:\w+\s+){0,2}?(?:deadline|due)\b', re.I)


def _is_deadline_date(qr, a, b):
    """True when the date written at a..b is itself called a deadline."""
    head = qr[:a]
    wd = re.search(r'(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*\.?,?\s*$', head, re.I)
    # "by Wed, Nov 4": the comma after the weekday is not a clause break
    before = (_CLAUSE_BREAK_RE.split(head[:wd.start()])[-1] + wd.group(0)) if wd \
        else _CLAUSE_BREAK_RE.split(head)[-1]
    after = _CLAUSE_BREAK_RE.split(qr[b:])[0]
    return bool(_DATE_CUE_BEFORE_RE.search(before.rstrip()[-40:])
                or _DATE_CUE_AFTER_RE.search(after[:40]))


def _is_event_day_mention(qr, a, b):
    """True when the date written at qr[a:b] is an EVENT day: a date mention
    that its own phrase does not call a deadline ("trip on Nov 14", "Nov 14:
    museum trip"). The role comes from the phrase around each mention, never
    from the date's value, so "Museum trip on Nov 14. Please RSVP by Nov 14."
    holds one event day and one deadline though both write the same day."""
    return not _is_deadline_date(qr, a, b)


def _event_days_agree(qr, a, b, value, anchor, event_days):
    """The clause that dates a to-do's deadline may also name the day of the
    EVENT ("RSVP for the museum trip on Nov 14 by Nov 10"). That deadline is
    the Nov 14 trip's. It belongs to this item only when the item's own
    occurrence day (`event_days`: the day or days of the event it is linked
    to, ISO) is one of the days the clause names, in the same year. When the
    item's event day is unknown the binding is uncertain, and an uncertain
    binding never lends a date: the phrase around the deadline (cut at
    commas and colons) may not name an event day at all. (With the day
    known, the WHOLE quote is read: "The museum trip is Nov 14; please RSVP
    by Nov 10" is the Nov 14 trip's, split by a semicolon or not.)"""
    lo_at, hi_at = 0, len(qr)
    if not event_days:
        c0, c1 = _clause_bounds(qr, a, b)
        clause = qr[c0:c1]
        p0, p1 = a - c0, b - c0
        lo = max([m_.end() for m_ in re.finditer(r'[,:]', clause) if m_.end() <= p0] or [0])
        hi = min([m_.start() for m_ in re.finditer(r'[,:]', clause) if m_.start() >= p1] or [len(clause)])
        lo_at, hi_at = c0 + lo, c0 + hi
    # each mention's role is read from the full text around it, though only the phrase's mentions count
    named = {d for x, y, d in _absolute_spans(qr, anchor)
             if lo_at <= x and y <= hi_at and _is_event_day_mention(qr, x, y)}
    if not named:
        return True
    return bool(event_days) and named <= set(event_days)


def deadline_governed(qr, value, anchor, title=None, ctx=None, subject='', whole='', event_days=None):
    """True when the quote writes `value` AS A DEADLINE: a deadline cue
    governs it in its own clause ("please RSVP by Nov 4"), and that clause is
    about this item's obligation when a title is given. "The party is Nov 7;
    please RSVP by Nov 4" has one deadline, Nov 4; Nov 7 is the event's day.
    A date the quote writes that cannot be placed in the text is not a
    deadline."""
    spans = _date_spans(qr, anchor)
    mine = [(a, b) for a, b, d in spans if d == value]
    if not mine:
        return False
    prev_end = 0
    for a, b, d in spans:
        if d == value:
            before_all = qr[prev_end:a]
            parts = _CLAUSE_BREAK_RE.split(before_all)
            seg = parts[-1]
            after_all = qr[b:]
            after = _CLAUSE_BREAK_RE.split(after_all)[0]
            role = bool(_DEADLINE_ROLE_BEFORE_RE.search(seg[-70:])
                        or _DEADLINE_ROLE_AFTER_RE.search(after[:40]))
            if role:
                clause = seg + qr[a:b] + after
                if title is None or ctx is None:
                    return True
                tk, ck = title_kinds(title), evidence_kinds(clause)
                # The same KIND of ask ("RSVP") is not the same ask: the clause
                # must also be about this item, not another event's.
                if tk and ck:
                    ok = bool(tk & ck) and quote_about_item(title, clause, subject, whole, ctx, kind_agrees=True, anchor=anchor)
                elif tk:
                    ok = quote_about_item(title, clause, subject, whole, ctx, anchor=anchor)
                else:
                    ok = ((not ck) and not names_foreign_event(title, clause)
                          and not names_other_obligation(title, clause, ctx)
                          and not names_other_occurrence(title, clause, anchor=anchor)) \
                        or quote_about_item(title, clause, subject, whole, ctx, anchor=anchor)
                # ... and the WHOLE clause the date sits in, even the part an earlier
                # date in it cut off ("the Saturday museum trip by Nov 4")
                if ok:
                    whole_clause = _clause_around(qr, a, b)
                    if names_other_obligation(title, whole_clause, ctx) \
                            or names_other_occurrence(title, whole_clause, anchor=anchor):
                        ok = False
                # ... and a clause that names the event's own day must name THIS
                # item's day: a later trip's deadline is not this trip's.
                if ok and not _event_days_agree(qr, a, b, value, anchor, event_days):
                    ok = False
                if ok:
                    return True
        prev_end = b
    return False


def _clause_bounds(text, a, b):
    """(start, end) of the clause of `text` that holds the span a..b, cut
    only at clause breaks (never at another date)."""
    start = 0
    for mm in _CLAUSE_BREAK_RE.finditer(text):
        if mm.end() <= a:
            start = mm.end()
        elif mm.start() >= b:
            return start, mm.start()
    return start, len(text)


def _clause_around(text, a, b):
    """The clause of `text` that holds the span a..b."""
    c0, c1 = _clause_bounds(text, a, b)
    return text[c0:c1]


# A clock time in a clause about doors, check-in, arrival, warm-ups, drop-off,
# pickup or setup is not when the event starts, unless the same clause says
# start / begins / kickoff / game time.
_NON_START_RE = re.compile(
    r"\b(?:doors?|gates?|check[- ]?in|checking in|arriv\w*|warm[- ]?ups?|warming up|drop[- ]?offs?|dropping off|"
    r"pick[- ]?ups?|picking up|set[- ]?ups?|setting up|registration (?:opens?|begins?)|sign[- ]?in|"
    r"early arrival|before[- ]?care)\b", re.I)
_START_WORD_RE = re.compile(
    r"\b(?:start\w*|begin\w*|kick[- ]?off|game ?time|first (?:game|match|pitch|race|round|event)|"
    r"tip[- ]?off|puck drop|curtain|show ?time|performance|ceremony)\b", re.I)
_TIME_CLAUSE_SPLIT_RE = re.compile(r"[,;\n]|\band\b|\bbut\b|\bthen\b|\bwhile\b|\bwith\b", re.I)


def _time_is_not_start(qr, q, m, mins):
    """True when every clause that carries this clock time is about doors,
    arrival, warm-ups, drop-off, pickup or setup, and none says it starts."""
    texts = [qr]
    sentence = sentence_around(q, m) if m else ''
    if sentence:
        texts.append(sentence)
    seen_non_start = False
    for text in texts:
        for clause in _TIME_CLAUSE_SPLIT_RE.split(text):
            if not clause.strip():
                continue
            try:
                has_time = mins in sl._clock_minutes(clause)
            except Exception:
                has_time = False
            if not has_time:
                continue
            if _START_WORD_RE.search(clause):
                return False
            if _NON_START_RE.search(clause):
                seen_non_start = True
    return seen_non_start


def _own_event_words(title, text):
    """True when `text` speaks of this item's own event: it shares the
    title's event noun, or (a title with none) one of the title's distinctive
    words. "Please RSVP by Nov 10." alone speaks of no event at all."""
    te, xe = event_nouns(title), event_nouns(text)
    if te:
        return bool(te & xe)
    words = {_stem(w) for w in re.findall(r'[a-z]{4,}', norm(title))} - \
        {_stem(w) for w in _TITLE_FILLER | _GENERIC_TITLE_WORDS}
    return bool(words & {_stem(w) for w in re.findall(r'[a-z]{4,}', norm(text))})


def deadline_context(q, m):
    """The words a deadline quote was cropped from, read from the cited
    message itself: (the full sentence it sits in, that sentence with the
    sentence before it and the one after it, in the same paragraph). The
    crop never decides what the deadline is about."""
    b = _sentence_bounds(q, m)
    if not b:
        return '', ''
    raw, start, end = b
    cur = raw[start + 1:end + 1]
    lo = start
    j = start
    while j > 0 and raw[j] in '.!?\n ':
        j -= 1                      # past the terminator(s) that close the sentence before
    if start > 0 and '\n\n' not in re.sub(r'[ \t]+', '', raw[j:start + 1]):
        lo = max(raw.rfind(c, 0, j + 1) for c in '.!?\n')
    hi = end
    k = end + 1
    while k < len(raw) and raw[k] in '.!?\n ':
        k += 1                      # past the terminator(s) that close this sentence
    if k < len(raw) and '\n\n' not in re.sub(r'[ \t]+', '', raw[end:k]):
        nxt = [raw.find(c, k) for c in '.!?\n']
        nxt = [e for e in nxt if e >= 0]
        hi = min(nxt) if nxt else len(raw) - 1
    return cur, raw[lo + 1:hi + 1]


def deadline_context_problem(q, m, value, anchor, title, event_days, new_item=False):
    """Why a deadline quote, read in the message it was cropped from, does
    NOT clearly belong to this item ('' when it does). The deadline is this
    item's only when the clause it sits in speaks of THIS item's event and
    names no other event day. A clause that speaks of no event ("Please RSVP
    by Nov 10.") is read together with the sentences around it, and the
    message's subject, and an event day anywhere in that window must be one of
    this item's own days. A window that names another day, another year or
    another event keeps the item undated; so does an unproved relationship
    (an unknown event day with an event day in the window). One exception, for
    a NEW item with NO event link only: a message that names exactly one other
    day in all, in a sentence about this item's own event, is an unambiguous
    invitation whose event the reader did not link, and keeps its stated
    deadline. A to-do linked to an event whose day did not verify gets no such
    exception."""
    if not title:
        return ''                      # nothing to bind the deadline to
    cur, window = deadline_context(q, m)
    if not cur:
        return ''
    own = bool(title) and _own_event_words(title, cur)
    scope = cur if own else f"{m.get('subject', '')}. {window}"
    if title and names_foreign_event(title, cur):
        return 'the full sentence the quote was cropped from is about another event'
    days = {d for x, y, d in _absolute_spans(scope, anchor)
            if _is_event_day_mention(scope, x, y)}
    if not days:
        return ''
    if event_days and days <= set(event_days):
        return ''
    if new_item and not event_days and len(days) == 1:
        whole = reply_head(m, cap=20000) or msg_text(m)
        every = {d for x, y, d in _absolute_spans(whole, anchor)
                 if _is_event_day_mention(whole, x, y)}
        day_sentences = [sent for sent in _SENTENCE_SPLIT_RE.split(f"{m.get('subject', '')}. {whole}")
                         if any(d in days for _x, _y, d in _absolute_spans(sent, anchor))]
        if every == days and day_sentences and all(_own_event_words(title, sent) for sent in day_sentences):
            return ''
    return ('the message names ' + ', '.join(sorted(days)) +
            ' next to the deadline, which is not this item\'s own day')


def _sentence_is_item_event(title, sent):
    """True when `sent` speaks of the event the title speaks of: it shares
    one of the title's event nouns and names no event noun the title lacks
    ("the museum fundraiser dinner" is not "the museum trip"). A title with
    no event noun falls back to a shared distinctive word."""
    te, xe = event_nouns(title), event_nouns(sent)
    if te:
        return bool(te & xe) and not (xe - te)
    return _own_event_words(title, sent)


def deadline_occurrence_problem(m, value, anchor, title, event_days, new_item=False):
    """Why the cited MESSAGE, read whole, dates this item's event on a day
    that is not this item's own ('' when it does not). The strict default for
    a deadline: the quote and the sentences around it prove nothing about
    WHICH occurrence the deadline belongs to. The whole fresh body (above any
    quoted text) and the subject are read; when any sentence that speaks of
    this item's event (it shares the title's event words) names an event day
    that is not one of the item's own verified days, the message is about
    another occurrence and the deadline is not applied (the item stays,
    undated). A message that names no day for this item's event leaves the
    other checks to decide, and a NEW item with no event link keeps its
    deadline only when the message names exactly one event day, which the
    stricter sibling check has already proved is the item's invitation."""
    if not title:
        return ''
    whole = reply_head(m, cap=20000) or msg_text(m)
    named = set()
    for sent in _SENTENCE_SPLIT_RE.split(f"{m.get('subject', '')}. {whole}"):
        if not sent.strip() or not _sentence_is_item_event(title, sent):
            continue
        for x, y, d in _absolute_spans(sent, anchor):
            if _is_event_day_mention(sent, x, y):
                named.add(d)
    if not named:
        return ''
    if event_days and named <= set(event_days):
        return ''
    if new_item and not event_days and len(named) == 1:
        return ''
    return ('the message dates this item\'s event ' + ', '.join(sorted(named)) +
            (' but the item\'s own day is ' + ', '.join(sorted(event_days)) if event_days
             else ' and the item\'s own day is not verified'))


def check_fact(fld, value, ev, msgs, mmap, ctx, title=None, event_days=None, new_item=False):
    """Verify one fact against its quote. Returns (ok, reason, record);
    record is {value, msg_id, quote, msg_time} (msg_time in UTC) when ok
    and the value is not empty. `event_days` is the day or days (ISO) of the
    event a to-do is linked to; a deadline quote that names an event day
    must name one of them. Pure: nothing is changed."""
    if value in (None, '', [], {}):
        return True, 'empty', None
    if not isinstance(ev, dict) or not isinstance(ev.get('m'), str) or not ev.get('m') \
            or not isinstance(ev.get('q'), str) or not ev.get('q'):
        return False, 'no evidence', None
    if fld == 'repeat':
        if not isinstance(value, dict):
            return False, 'repeat is not a schedule', None
    elif not isinstance(value, str):
        return False, f'{fld} is not text', None
    mid = mmap.get(ev['m'])
    m = msgs.get(mid)
    ok, why = quote_ok(ev['q'], m)
    if not ok:
        return False, why, None
    if m.get('ours'):
        return False, 'our own letter is never evidence', None
    q = ev['q']
    origin, inside_fwd = forwarded_origin(q, m, ctx.tz)
    when = origin or m['when']
    anchor = when.date()
    qr = re.sub(r'([A-Za-z])(\d)', r'\1 \2', q)   # "Party Date1/23/2027" -> readable
    if fld in _STRICT_FIELDS:
        if in_quoted_block(q, m):
            return False, 'quote is only inside quoted/forwarded text', None
        if is_owner_sender(m.get('from'), ctx):
            return False, "her own sent words can't supply a fact", None
        if quote_in_question(q, m):
            return False, "a question or proposal can't supply a fact", None
    if title and fld in ('start', 'end', 'time', 'place') \
            and names_foreign_event(title, f"{q} {sentence_around(q, m) or ''}"):
        return False, 'the quote is about another item (a different event)', None
    if fld in ('start', 'end', 'deadline'):
        days = sl.quote_dates(qr, anchor)
        if value not in days:
            return False, f'date {value} not read from quote (reads {sorted(days)})', None
        for wm in re.finditer(
                r'\b(mon|tue|wed|thu|fri|sat|sun)[a-z]*\.?,?\s+([a-z]{3,9}\.?\s+\d{1,2}|\d{1,2}/\d{1,2})',
                q, re.I):
            d = date_reader.to_iso(wm.group(2), anchor)
            if d and d[:10] == value and date.fromisoformat(value).weekday() != WD[wm.group(1).lower()[:3]]:
                return False, f'weekday {wm.group(1)} does not match {value}', None
        if fld == 'deadline':
            if not CUE.search(q):
                return False, 'deadline quote has no deadline word', None
            if not deadline_governed(qr, value, anchor, title=title, ctx=ctx,
                                     subject=m.get('subject', ''), whole=msg_text(m), event_days=event_days):
                return False, f'date {value} is not the deadline in the quote (no deadline cue governs it)', None
            why_ctx = deadline_context_problem(q, m, value, anchor, title, event_days, new_item=new_item)
            if why_ctx:
                return False, why_ctx, None
            why_occ = deadline_occurrence_problem(m, value, anchor, title, event_days, new_item=new_item)
            if why_occ:
                return False, why_occ, None
        if fld in ('start', 'end') and _only_as_deadline(qr, value, anchor):
            return False, f'date {value} is a deadline in the quote, not the event day', None
    elif fld == 'time':
        mins = minutes(value)
        # A bare H:MM is read both ways round the clock only when the quote
        # states no AM/PM for it; "3:30 PM" never proves 3:30 AM.
        bare = {(int(h) % 12) * 60 + int(mm) for h, mm in _BARE_CLOCK_RE.findall(qr)}
        if mins is None or (mins not in sl._clock_minutes(qr) and (mins % 720) not in bare):
            return False, f'time {value} not in quote', None
        if _time_is_not_start(qr, q, m, mins):
            return False, f'time {value} is a doors/arrival/setup time in the quote, not the start', None
    elif fld == 'place':
        words = re.findall(r'[a-z0-9]{3,}', norm(value))
        text = norm(msg_text(m))
        hit = sum(1 for w in words if w in text)
        if not words or hit / len(words) < 0.6:
            return False, 'place not in message', None
    elif fld == 'repeat':
        wds = _repeat_weekdays(value.get('weekdays'))
        if not wds:
            return False, 'repeat has no weekdays', None
        qd = sl.quote_dates(qr, anchor)
        if not all(re.search(_WEEKDAY_TOKEN[w], q, re.I) for w in wds):
            # A weekly series quoted only as "Sept 20 - Nov 22": the start
            # date's own weekday is the proof.
            fd = value.get('from')
            ud = value.get('until')
            proven = False
            if isinstance(fd, str) and len(wds) == 1:
                try:
                    proven = date.fromisoformat(fd).strftime('%a').lower() == wds[0] and (
                        fd in qd or (isinstance(ud, str) and ud in qd and
                                     date.fromisoformat(ud).strftime('%a').lower() == wds[0]))
                except Exception:
                    proven = False
            if not proven:
                return False, 'repeat weekdays not in quote', None
        # A bound the quote does not state is dropped, not guessed.
        value = dict(value)
        value['weekdays'] = [w.capitalize() for w in wds]
        for bound in ('from', 'until'):
            if value.get(bound) and value[bound] not in qd:
                value[bound] = None
    rec = {'value': value, 'msg_id': mid, 'quote': q, 'msg_time': _utc(when)}
    if inside_fwd and origin is None:
        rec['origin_unknown'] = True          # a forward whose original date is unreadable
    return True, '', rec


_ORD_WORDS = {1: 'first', 2: 'second', 3: 'third', 4: 'fourth', 5: 'fifth', 6: 'sixth', 7: 'seventh',
              8: 'eighth', 9: 'ninth', 10: 'tenth', 11: 'eleventh', 12: 'twelfth'}


def grade_patterns(child):
    """Regexes for the ways a message names this kid's grade ("2nd",
    "grade 2", "second graders", "Pre-K", "Kindergarten"). Empty when the
    grade is unknown."""
    raw = child.get('current_grade')
    if raw in (None, ''):
        raw = child.get('grade')
    s = norm(str(raw)) if raw not in (None, '') else ''
    n = None
    if re.fullmatch(r'-?\d+', s):
        n = int(s)
    elif re.search(r'pre-?k|nursery|\b3k\b', s):
        n = -1
    elif s in ('k', 'kindergarten'):
        n = 0
    else:
        m = re.search(r'(\d+)', s)
        n = int(m.group(1)) if m else None
    if n is None:
        return []
    if n < 0:
        return [r'\bpre-?\s?k\b', r'\bnursery\b', r'\b3k\b']
    if n == 0:
        return [r'\bkindergarten\b', r'\bk\b']
    pats = [rf'\b{n}(?:st|nd|rd|th)\b', rf'\bgrade\s*{n}\b']
    if n in _ORD_WORDS:
        pats.append(rf'\b{_ORD_WORDS[n]}[- ]grad')
    return pats


def check_kid(kid, ev, msgs, mmap, ctx, text_hints=()):
    """A kid tag needs its words. 'Family' and '' are always allowed (school
    wide / unsure). A named kid needs a quote in a message where the kid's
    name or nickname, or a grade/class of that kid, appears; with no
    evidence given the name must appear in the item's own title or fact
    quotes (`text_hints`). Returns (kid_or_blank, reason)."""
    kid = (kid or '').strip()
    if not kid or kid.lower() in ('family', 'unknown'):
        return ('Family' if kid.lower() == 'family' else ''), ''
    canon = next((n for n in ctx.names if norm(n) == norm(kid)), None)
    if canon is None:
        return '', 'kid is not on the roster'
    aliases = ctx.kid_aliases(canon)
    child = next((c for c in ctx.children if norm(c.get('name')) == norm(canon)), {})
    markers = [r'\b' + re.escape(norm(child.get(k))) + r'\b'
               for k in ('class_identifier', 'class_name') if norm(child.get(k))]
    markers += grade_patterns(child)

    def _hit(text):
        # Form fields come glued ("Child NameLucie grosbard"): split on case.
        t = norm(re.sub(r'([a-z])([A-Z])', r'\1 \2', str(text or '')))
        return any(re.search(r'\b' + re.escape(a) + r'\b', t) for a in aliases) or \
            any(re.search(x, t) for x in markers)

    if isinstance(ev, dict) and ev.get('m') and ev.get('q'):
        m = msgs.get(mmap.get(ev['m']))
        ok, why = quote_ok(ev['q'], m)
        if not ok:
            return '', f'kid quote: {why}'
        if _hit(ev['q']) or _hit(m.get('subject', '')):
            return canon, ''
        return '', 'kid quote does not name the kid or fit their grade'
    if any(_hit(t) for t in text_hints if t):
        return canon, ''
    return '', 'no evidence for the kid'


# ---------------------------------------------------------------------------
# Apply the reader's answer to the store
# ---------------------------------------------------------------------------

_GENERIC_TITLE_WORDS = {
    'class', 'classes', 'practice', 'form', 'forms', 'after', 'school', 'fall', 'sign', 'fill', 'party',
    'birthday', 'with', 'from', 'meeting', 'event', 'day', 'new', 'time', 'rsvp', 'email', 'grade', 'this',
    'that', 'your', 'about', 'week', 'spring', 'winter', 'summer'}
_INVITE_SERVICES = re.compile(r'paperless ?post|evite|punchbowl|sign ?up ?genius|partiful|canva', re.I)
MAX_SOURCES = 12


def _older(rec, old_rec):
    """True when the new fact's message is OLDER than the one behind the
    old value (newer wins). A forward whose original date is unknown counts
    as older than anything, so it can fill a gap but never move a fact."""
    if rec.get('origin_unknown'):
        return True
    return (rec.get('msg_time') or '') < (old_rec.get('msg_time') or '')


def _kid_mention(m, ctx):
    low = norm(msg_text(m))
    if any(norm(n) in low for n in ctx.names):
        return True
    if any(re.search(r'\b' + re.escape(w) + r'\b', low) for w in ctx.family_words if len(w) >= 4):
        return True
    return bool(_INVITE_SERVICES.search(msg_text(m)) or re.search(r'\b\d+(st|nd|rd|th) grade\b', low))


def _title_tokens(title, ctx):
    stop = set(_GENERIC_TITLE_WORDS) | {norm(n) for n in ctx.names} | \
        {norm(n) + 's' for n in ctx.names}
    return set(re.findall(r'[a-z]{4,}', norm(title))) - stop


_TITLE_FILLER = {'with', 'from', 'this', 'that', 'your', 'about', 'after', 'their', 'have', 'will',
                 'what', 'when', 'where', 'please'}


def _title_words(title, ctx):
    """The title's distinctive words; when every word is generic ("Practice",
    "Birthday party") the plain words minus kid names and filler."""
    toks = _title_tokens(title, ctx)
    if toks:
        return toks
    stop = {norm(n) for n in ctx.names} | {norm(n) + 's' for n in ctx.names} | _TITLE_FILLER
    return set(re.findall(r'[a-z]{4,}', norm(title))) - stop


def _stem(word):
    return word[:-1] if word.endswith('s') else word


def _shares_title_word(title, text, ctx):
    want = {_stem(w) for w in _title_words(title, ctx)}
    have = {_stem(w) for w in re.findall(r'[a-z]{4,}', norm(text))}
    return bool(want & have)


# The nouns that name WHICH event a sentence is about. A quote that names an
# event the item does not ("picnic" for a museum trip, "picture day" for a
# book fair) is about something else, whatever kind of ask or weekday it
# shares. Synonyms share one group so "match" and "game" are one event.
_EVENT_NOUN_GROUPS = (
    ('picnic',), ('museum',), ('zoo',), ('aquarium',), ('trip', 'outing', 'excursion'), ('tour',),
    ('game', 'match', 'scrimmage', 'tournament'), ('practice',), ('fair',), ('sale', 'auction'),
    ('picture', 'portrait'), ('assembly',), ('conference', 'conferences'), ('dance',), ('camp',),
    ('performance', 'concert', 'recital'), ('graduation',), ('ceremony',),
    ('festival', 'carnival'), ('parade',), ('fundraiser', 'gala'), ('orientation',), ('tryout', 'tryouts'),
    ('workshop', 'clinic'), ('banquet', 'luncheon'), ('bbq', 'barbecue'),
    ('rehearsal',), ('exam', 'test'), ('hike',), ('sleepover',), ('playdate',), ('party', 'celebration'),
    ('swim', 'swimming'), ('library',), ('expo',), ('race',), ('meet',), ('field',), ('curriculum',),
    ('open',), ('retreat',), ('service',))
_EVENT_NOUN_OF = {_stem(w): grp[0] for grp in _EVENT_NOUN_GROUPS for w in grp}
# Too common to say which event it is; they are left out of the comparison.
for _w in ('field', 'open', 'service', 'library', 'swim', 'meet', 'race'):
    _EVENT_NOUN_OF.pop(_stem(_w), None)


def event_nouns(text):
    """The event nouns a text names, one canonical word per group."""
    return {_EVENT_NOUN_OF[_stem(w)] for w in re.findall(r'[a-z]{3,}', norm(text))
            if _stem(w) in _EVENT_NOUN_OF}


def names_foreign_event(title, text):
    """True when `text` names an event the item's title does not: the title
    names an event, the text names one, and they share none."""
    te, xe = event_nouns(title), event_nouns(text)
    return bool(te and xe and not (xe & te))


# A title like "Eagles vs. Hawks" or "Maya's birthday" names no event noun;
# "game" and "party" there are only what the title already is.
_DESCRIPTOR_NOUNS = {'game', 'practice', 'party', 'performance', 'tournament'}


def names_extra_event(title, text):
    """Stricter, for a quote with nothing else tying it to the item: true
    when the text names an event noun the title lacks (a plain descriptor
    like "game" or "party" does not count against a title that has no event
    noun of its own)."""
    te = event_nouns(title)
    extra = event_nouns(text) - te
    return bool(extra - _DESCRIPTOR_NOUNS) if not te else bool(extra)


def day_names_item(title, sentence):
    """A weekday or date alone never names an item. With the item's day in
    the sentence it also needs the item's kind of event in the same words
    ("Saturday's game is rescheduled", for a game): an event noun the item
    shares, and no event it does not have. A title that names no event noun
    ("Eagles vs. Hawks") is matched by a plain descriptor only."""
    te, xe = event_nouns(title), event_nouns(sentence)
    if not xe:
        return False
    return (bool(xe & te) and xe <= te) if te else xe <= _DESCRIPTOR_NOUNS


_PART_OF_DAY_RE = re.compile(r'\b(morning|afternoon|evening|night)\b', re.I)
_SESSION_RE = re.compile(r'\b(?:session|group|section|shift)\s+(\w{1,2})\b|\b(first|second|third|fourth|1st|2nd|3rd|4th)\s+'
                         r'(?:session|group|section|shift)\b|\bweek\s+(\d{1,2})\b', re.I)
_WEEKDAY_WORD_RE = re.compile(
    r'\b(mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun)(?:day|sday|nesday|rsday|urday)?\b\.?', re.I)
# A weekday or clock time right after a deadline cue is WHEN the answer is due
# ("by Friday", "before 5 pm", "by Wed, Nov 4"), not which occurrence it is.
_DEADLINE_TAIL_RE = re.compile(
    r'\b(?:by|before|until|till|due|deadline(?: is)?|no later than|on or before|closes?)\s+'
    r'(?:(?:mon|tue|wed|thu|fri|sat|sun)\w*\.?,?\s*)?(?:\d{1,2}(?::\d{2})?\s*(?:[ap]\.?m\.?)?\b)?', re.I)
_WEEKDAY_BEFORE_DATE_RE = re.compile(
    r'\b(?:mon|tue|wed|thu|fri|sat|sun)\w*\.?,?\s+(?=(?:[a-z]{3,9}\.?\s+\d{1,2}|\d{1,2}/\d{1,2}))', re.I)


def _occurrence_marks(text, anchor=None):
    """What says WHICH occurrence of an event a text is about: a part of the
    day, a session / group / week number, a clock time, a weekday. Dates and
    the deadline's own weekday or clock ("by Friday", "before 5 pm") are not
    marks. Returns {class: set}."""
    t = str(text or '')
    marks = {}
    if anchor is not None:
        # Calendar dates (year resolved) say which occurrence it is; the date
        # a deadline cue governs is the deadline, not the occurrence.
        days = {d for x, y, d in _absolute_spans(t, anchor) if not _is_deadline_date(t, x, y)}
        if days:
            marks['date'] = days
    t = _DEADLINE_TAIL_RE.sub(' ', t)
    t = _WEEKDAY_BEFORE_DATE_RE.sub(' ', t)
    # the clock right after a date ("by Nov 4 at 5 PM") is that date's own time
    t = re.sub(r'(?<=\d)\s*,?\s*(?:at|@)?\s*\d{1,2}(?::\d{2})?\s*(?:[ap]\.?m\.?|noon)', ' ', t, flags=re.I)
    pod = {m.lower() for m in _PART_OF_DAY_RE.findall(t)}
    if pod:
        marks['part'] = pod
    ses = set()
    for a, b, c in _SESSION_RE.findall(t):
        v = (a or b or c).lower()
        v = {'first': '1', '1st': '1', 'second': '2', '2nd': '2', 'third': '3', '3rd': '3',
             'fourth': '4', '4th': '4'}.get(v, v)
        ses.add(v)
    if ses:
        marks['session'] = ses
    try:
        clocks = set(sl._clock_minutes(t))
    except Exception:
        clocks = set()
    if clocks:
        marks['clock'] = clocks
    days = {m.group(1).lower()[:3] for m in _WEEKDAY_WORD_RE.finditer(t)}
    if days:
        marks['weekday'] = days
    return marks


def names_other_occurrence(title, text, anchor=None):
    """True when the text names a different occurrence than the title does:
    in some class both say something (a part of the day, a session, a clock
    time, a weekday) and the two do not overlap. "Morning session" is not the
    afternoon one; Friday is not Saturday."""
    a, b = _occurrence_marks(title, anchor), _occurrence_marks(text, anchor)
    return any(a[k] and b[k] and not (a[k] & b[k]) for k in a.keys() & b.keys())


def names_other_obligation(title, text, ctx):
    """True when the title names an event and the text names a DIFFERENT one
    beside it without the title's own (the museum FUNDRAISER is not the
    museum TRIP). One shared word ("museum") is never enough: the text must
    carry the item's own event nouns (its head noun, "trip") or every
    distinctive word of the title."""
    te, xe = event_nouns(title), event_nouns(text)
    if not te or not (xe - te):
        return False
    if te <= xe:
        return False
    want = {_stem(w) for w in _title_words(title, ctx)}
    have = {_stem(w) for w in re.findall(r'[a-z]{4,}', norm(text))}
    return not (want and want <= have)


def quote_about_item(title, clause, subject, whole, ctx, kind_agrees=False, anchor=None):
    """Is this clause about THIS item? It names no event the item is not; and
    the item's own distinctive words are in the clause or the subject, or the
    message is about one event only (the item's own) and says its words.
    Sharing a kind of ask ("RSVP") or a weekday never makes a quote about an
    item on its own: with the kind agreeing, the message must at least name no
    other event (a picnic's RSVP is not a museum trip's); with the kind not
    agreeing, the message must also say the item's own words."""
    if names_foreign_event(title, clause):
        return False
    # Sharing a word is not sharing the obligation: another kind of event
    # (the museum fundraiser) or another occurrence (the afternoon session)
    # in the clause refuses the quote whatever words are shared.
    if names_other_obligation(title, clause, ctx) or names_other_occurrence(title, clause, anchor=anchor):
        return False
    if _shares_title_word(title, f'{clause} {subject}', ctx):
        return True
    if names_extra_event(title, whole or clause):
        return False
    if kind_agrees:
        return True
    return bool(whole and _shares_title_word(title, whole, ctx))


def _in_item_thread(item, m, corpus):
    """True when the message is one the item already points at, or sits in
    the same email thread as one of them."""
    mid, thread = m.get('id'), m.get('thread_id')
    for sid in list(item.get('sources') or []) + list(item.get('mentions') or []):
        if sid == mid:
            return True
        other = corpus.get(sid)
        if other and thread and other.get('thread_id') == thread:
            return True
    return False


def _from_item_source_sender(item, m, corpus):
    """True when the message comes from the exact address of one of the emails
    the item already rests on. (A domain never ties anything: a school sends
    many unrelated notices.)"""
    addr = sender_address(m)
    if not addr or '@' not in addr:
        return False
    ids = list(item.get('sources') or []) + [
        (f or {}).get('msg_id') for f in (item.get('facts') or {}).values() if f]
    for sid in ids:
        other = corpus.get(sid)
        if other and other.get('id') != m.get('id') and sender_address(other) == addr:
            return True
    return False


def _names_item_day(item, sentence, m, weekday=True, exact_date=True):
    """Does the sentence name one of the item's own days, by its date
    (`exact_date`) or by its weekday (`weekday`)? A date is much stronger
    evidence than a weekday."""
    anchor = m['when'].date() if m.get('when') else None
    for fld in ('start', 'end', 'deadline'):
        val = ((item.get('facts') or {}).get(fld) or {}).get('value')
        if not isinstance(val, str) or not val:
            continue
        if exact_date and anchor is not None and val in sl.quote_dates(sentence, anchor):
            return True
        wd = _weekday_of(val)
        if weekday and wd is not None:
            key = _DOW[wd].lower()
            if re.search(_WEEKDAY_TOKEN[key], sentence, re.I):
                return True
    return False


def tied_to_item(item, m, q, ctx, corpus, allow_day=False, allow_address=False, move=False):
    """Is this message's quoted sentence (or its subject) about this item?
    For a close or cancel it is when the sentence or subject shares a
    distinctive title word, or the message is already one of the item's
    emails or in their thread. For a MOVE (`move=True`) the quote itself
    must name the item: its sentence shares a distinctive title word, or
    (`allow_day`) names the item's own date or weekday; the subject (or the
    thread) counts only together with a title word, and a sender's address
    or domain never ties anything (`allow_address` is accepted for old
    callers and ignored for moves)."""
    if not m:
        return False
    sentence = sentence_around(q, m) or str(q or '')
    title = item.get('title') or ''
    if move:
        # The words of a different event are never about this item, however
        # many days or kinds of ask they share with it.
        if names_foreign_event(title, sentence):
            return False
        if _shares_title_word(title, sentence, ctx):
            return True
        # A day alone ties only a sentence that names no event of its own:
        # "Thursday's picture day moved to Nov 9" is not about Thursday's book fair.
        if allow_day:
            # Its own DATE in the words, with no other event named, is enough;
            # a weekday alone needs the item's own kind of event beside it.
            if _names_item_day(item, sentence, m, weekday=False) and not names_extra_event(title, sentence):
                return True
            if _names_item_day(item, sentence, m, exact_date=False) and day_names_item(title, sentence):
                return True
        return bool(_in_item_thread(item, m, corpus)
                    and _shares_title_word(title, f"{sentence} {m.get('subject', '')}", ctx))
    if _shares_title_word(title, f"{sentence} {m.get('subject', '')}", ctx):
        return True
    if _in_item_thread(item, m, corpus):
        return True
    if allow_address and _from_item_source_sender(item, m, corpus):
        return True
    return bool(allow_day and _names_item_day(item, sentence, m))


def _names_other_item(item, store, m, q, ctx):
    """The quote's sentence is about a DIFFERENT open item (it shares a
    distinctive title word with that item and none with this one)."""
    sentence = sentence_around(q, m) or str(q or '')
    if _shares_title_word(item.get('title') or '', sentence, ctx):
        return False
    for other in (store.get('items') or {}).values():
        if other is item or other.get('status') != 'open' or other.get('id') == item.get('id'):
            continue
        if _shares_title_word(other.get('title') or '', sentence, ctx):
            return True
    return False


def _weekday_of(iso):
    try:
        return date.fromisoformat(iso).weekday()
    except Exception:
        return None


def _add_source(item, mid, role):
    if not mid:
        return
    srcs = item.setdefault('sources', [])
    if mid not in srcs:
        srcs.append(mid)
    roles = item.setdefault('source_roles', {})
    roles.setdefault(mid, role)
    if len(srcs) > MAX_SOURCES:
        # Keep the origin and the newest.
        keep = srcs[:1] + srcs[-(MAX_SOURCES - 1):]
        for dropped in set(srcs) - set(keep):
            roles.pop(dropped, None)
        item['sources'] = keep


def _add_mention(item, mid):
    """A message that touched an item without being the words behind any
    fact (a newsletter that lists it, a reminder). Kept for the record; it
    is NOT a source, so it is not re-shown to the reader every day."""
    if not mid:
        return
    ms = item.setdefault('mentions', [])
    if mid not in ms:
        ms.append(mid)
        del ms[:-MAX_SOURCES]


_ITEM_TEXT_KEYS = ('ref', 'action', 'title', 'kind', 'certainty', 'note', 'same_as', 'event_of',
                   'start', 'end', 'time', 'place')


def _clean_item(a, log):
    """One item of the reader's answer with its shapes checked, or None
    (with a `rejected` entry) when it cannot be used. The answer is model
    text: a label that is a list, a kid that is a number or evidence that is
    a string must cost that one item, never the run."""
    if not isinstance(a, dict):
        log['rejected'].append(('?', 'item is not an object'))
        return None
    ref = a.get('ref')
    if not isinstance(ref, str) or not ref:
        log['rejected'].append(('?', 'item has no text label'))
        return None
    for key in _ITEM_TEXT_KEYS:
        v = a.get(key)
        if v is not None and not isinstance(v, str):
            log['rejected'].append((ref, f'{key} is not text'))
            return None
    kid = a.get('kid')
    if kid is not None and not isinstance(kid, str):
        log['rejected'].append((ref, 'kid is not text'))
        return None
    dl = a.get('deadline')
    if dl is not None and not (isinstance(dl, dict) and all(
            dl.get(k) is None or isinstance(dl.get(k), str) for k in ('date', 'type'))):
        log['rejected'].append((ref, 'deadline is not a date and a type'))
        return None
    rep = a.get('repeat')
    if rep is not None and not (isinstance(rep, dict) and all(
            rep.get(k) is None or isinstance(rep.get(k), str) for k in ('from', 'until'))):
        log['rejected'].append((ref, 'repeat is not a schedule'))
        return None
    out = dict(a)
    if out.get('kind') not in ('event', 'todo'):
        out['kind'] = None
    if out.get('certainty') not in ('confirmed', 'planned'):
        out['certainty'] = None
    ev = a.get('evidence')
    if ev is not None and not isinstance(ev, dict):
        log['rejected'].append((ref, 'evidence is not an object'))
        return None
    clean_ev = {}
    for fld, e in (ev or {}).items():
        if e is None:
            continue
        if isinstance(e, dict) and isinstance(e.get('m'), str) and isinstance(e.get('q'), str):
            clean_ev[str(fld)] = e
        else:
            log['rejected'].append((ref, f'evidence for {fld} is malformed; treated as none'))
    out['evidence'] = clean_ev
    return out


def _clean_message_decision(d):
    if not isinstance(d, dict) or not isinstance(d.get('m'), str):
        return None
    out = dict(d)
    out['decision'] = d.get('decision') if isinstance(d.get('decision'), str) else None
    items = d.get('items')
    out['items'] = [x for x in items if isinstance(x, str)] if isinstance(items, list) else []
    out['reason'] = d.get('reason') if isinstance(d.get('reason'), str) else ''
    return out


def _clean_answer(answer, log):
    if not isinstance(answer, dict):
        return {'items': [], 'messages': []}
    raw_items, raw_msgs = answer.get('items'), answer.get('messages')
    if raw_items is not None and not isinstance(raw_items, list):
        log['rejected'].append(('?', 'items is not a list'))
        raw_items = []
    if raw_msgs is not None and not isinstance(raw_msgs, list):
        raw_msgs = []
    items = [c for c in (_clean_item(a, log) for a in (raw_items or [])) if c is not None]
    msgs = [c for c in (_clean_message_decision(d) for d in (raw_msgs or [])) if c is not None]
    return {'items': items, 'messages': msgs}


def _event_item_days(it):
    """The day or days (ISO) a stored event happens: its start, through its
    last day when it runs several. Empty when it has no verified day."""
    start = fact_value(it, 'start') if it else None
    if not start:
        return set()
    out = {start}
    end = fact_value(it, 'end')
    try:
        d0, d1 = date.fromisoformat(start), date.fromisoformat(end) if end else None
        while d1 and d0 < d1 and len(out) < 62:
            d0 += timedelta(days=1)
            out.add(d0.isoformat())
    except ValueError:
        pass
    return out


def _linked_event_days(a, old, items, imap, nlabel, answer):
    """The days of the event a to-do is linked to (`event_of`), so a deadline
    quote that names an event day can be tied to THIS occurrence. A linked
    event already in the store, or one created earlier in this answer, uses
    its VERIFIED days (a start that failed its check is blank, so it gives
    nothing); the answer's own unchecked claim never counts, whatever the
    order of the items. Unknown links give an empty set."""
    eo = a.get('event_of') or (old or {}).get('event_of')
    if not eo:
        return set()
    iid = imap.get(eo) or nlabel.get(eo) or (eo if eo in items else None)
    if iid and items.get(iid):
        return _event_item_days(items[iid])
    # An event proposed in the same answer that has not been verified yet
    # supports nothing: its day is the reader's claim, not a checked fact.
    return set()


def apply_answer(store, maps, answer, corpus, as_of, ctx, truncated=False):
    """Check every fact in the reader's answer and write the result into the
    store. Returns a log. Nothing the reader says is trusted: a fact that
    fails its check is blanked (a new item) or the old value is kept (an
    update); the item always stays."""
    mmap, imap = maps['m'], maps['i']
    today = as_of.date().isoformat()
    items = store.setdefault('items', {})
    log = {'blanked': [], 'rejected': [], 'new': [], 'updated': [], 'closed': [], 'moves': [],
           'same_as': [], 'omitted_open': [], 'undecided_new_msgs': [], 'possible_dup': [],
           'weak_skips': [], 'unsure_moves': [], 'kid_blanked': [], 'corrected': [],
           'resurfaced': [], 'decided': [], 'conflicts': [], 'wording_stripped': []}
    nlabel = {}
    seen_refs = set()
    touched = set()                    # ids of items created or updated this run
    answer = _clean_answer(answer, log)
    # An event a to-do is linked to is checked BEFORE that to-do, whatever order
    # the reader wrote them in: only the event's VERIFIED days may support the
    # to-do's deadline, so the event's own check has to have run.
    _targets = {x.get('event_of') for x in answer.get('items') or [] if x.get('event_of')}
    answer['items'] = sorted(answer.get('items') or [], key=lambda x: 0 if x.get('ref') in _targets else 1)
    # The emails the reader says each item came out of: what those emails say
    # about the item (a "separate form") counts even when the item cites none.
    named_in = {}
    for d in answer.get('messages') or []:
        mid_ = mmap.get(d.get('m'))
        for x in d.get('items') or []:
            if mid_ and mid_ not in named_in.setdefault(x, []):
                named_in[x].append(mid_)
    for a in answer['items']:
        ref, act = a['ref'], str(a.get('action') or '')
        seen_refs.add(ref)
        if act == 'unchanged':
            continue
        if ref.startswith('I') and ref not in imap:
            log['rejected'].append((ref, 'unknown I-label'))
            continue
        if act in ('close', 'cancel'):
            _apply_close(store, a, ref, act, imap, mmap, corpus, ctx, today, log)
            continue
        if act == 'same_as':
            tgt = a.get('same_as')
            if tgt in imap and _same_as_ok(items.get(imap[tgt]), dict(a, _msgs=named_in.get(ref, [])),
                                           ctx, corpus, mmap):
                iid = imap[tgt]
                log['same_as'].append((a.get('title'), items[iid]['title']))
                nlabel[ref] = iid
                for ev in (a.get('evidence') or {}).values():
                    mid = mmap.get((ev or {}).get('m'))
                    if mid and not corpus.get(mid, {}).get('ours'):
                        _add_source(items[iid], mid, 'reminder')
                continue
            if tgt in imap:
                log['rejected'].append((a.get('title'), 'same_as refused: not provably the same kind, obligation and occurrence; kept as its own item'))
            act = 'new'
        if act not in ('new', 'update'):
            log['rejected'].append((ref, f'unknown action {act!r}'))
            continue
        old = None
        iid = None
        if act == 'update':
            iid = imap.get(ref)
            old = items.get(iid)
            if old is None:
                log['rejected'].append((ref, 'update of an unknown item'))
                continue
            if old['status'] in ('done', 'cancelled', 'merged'):
                for ev in (a.get('evidence') or {}).values():
                    mid = mmap.get((ev or {}).get('m')) if isinstance(ev, dict) else None
                    if mid and not corpus.get(mid, {}).get('ours'):
                        _add_mention(old, mid)
                log['rejected'].append((old['title'], f"update of a {old['status']} item: not reopened"))
                continue
        rec = _build_item(store, a, old, iid, mmap, corpus, ctx, today, log,
                          event_days=_linked_event_days(a, old, items, imap, nlabel, answer))
        if rec is None:
            continue
        if old is None:
            probe = dict(rec, sources=list(rec['sources']) + [x for x in named_in.get(ref, [])
                                                              if x not in rec['sources']])
            dup = _exact_duplicate(items, rec)
            if dup and says_separate(rec['title'], _item_sentences(probe, corpus, ctx)):
                dup = None
            if dup:
                log['same_as'].append((rec['title'], items[dup]['title'] + ' (code exact match)'))
                nlabel[ref] = dup
                for mid in rec['sources']:
                    _add_source(items[dup], mid, 'reminder')
                continue
            gone = _closed_twin(items, probe, today, corpus, ctx)
            if gone:
                # The parent already did this, or it is over, or she hid it:
                # a reminder about it does not bring it back.
                log['rejected'].append((rec['title'], f"already {items[gone]['status']}: not created again"))
                nlabel[ref] = gone
                for mid in rec['sources']:
                    _add_mention(items[gone], mid)
                continue
            _flag_possible_dup(items, rec, ctx, log)
        items[rec['id']] = rec
        nlabel[ref] = rec['id']
        touched.add(rec['id'])
        (log['updated'] if old else log['new']).append(rec['title'])
    # event_of labels -> ids
    for it in items.values():
        eo = it.get('event_of')
        if eo:
            it['event_of'] = imap.get(eo) or nlabel.get(eo) or (eo if eo in items else None)
    for lab, iid in imap.items():
        if lab not in seen_refs and items.get(iid, {}).get('status') == 'open':
            log['omitted_open'].append(items[iid]['title'])
    # An answer cut off at the token limit may have lost the item changes that
    # follow its message decisions (and the last item may itself be cut): a
    # message counts as decided only when every item it names came back whole.
    returned = [a['ref'] for a in answer['items']]
    trusted = (set(returned[:-1]) if truncated else None)
    _record_decisions(store, answer, mmap, imap, nlabel, seen_refs, corpus, ctx, today, log, trusted)
    inv = {v: k for k, v in mmap.items()}
    decided_now = set(log['decided'])
    log['undecided_new_msgs'] = [inv.get(mid) for mid in maps.get('new', [])
                                 if mid not in decided_now]
    # Remember which senders have produced kid items (a bulk sender that has
    # never produced one may be shortened next time).
    for iid in touched:
        for addr in {sender_address(corpus.get(mid) or {})
                     for mid in items[iid].get('sources', [])} - {''}:
            store.setdefault('senders', {})[addr] = store['senders'].get(addr, 0) + 1
    return log


# Words that make one form / payment / trip a DIFFERENT obligation from
# another with the same opening ("museum form" vs "museum photo consent form").
_QUALIFIER_WORDS = {'photo', 'consent', 'permission', 'medical', 'waiver', 'media', 'health', 'allergy',
                    'emergency', 'transportation', 'bus', 'lunch', 'payment', 'fee', 'deposit', 'balance',
                    'release', 'liability', 'immunization', 'physical'}
# An email that says it is another form, a second one, a new one: two items.
_SEPARATE_RE = re.compile(
    r"\b(?:separate|another|second|additional|different|extra|new|also)\b\W+(?:\w+\W+){0,2}"
    r"(?:forms?|slips?|waivers?|consent|permission|paperwork|packets?|payments?|fees?|registrations?|"
    r"sign-?ups?|rsvps?|orders?|task|item)\b|\bin addition to\b|\bnot the same\b", re.I)


def same_thing_words(title_a, title_b, ctx):
    """Two titles can be one item only when what they NAME agrees: the
    distinctive nouns of each side are inside the other's (a zoo visit is not
    a museum tour), no event noun conflicts, and neither adds a word that
    makes it a different obligation (a photo consent form is not the museum
    form)."""
    ea, eb = event_nouns(title_a), event_nouns(title_b)
    if ea and eb and not (ea & eb):
        return False
    wa, wb = _twin_words(title_a, ctx), _twin_words(title_b, ctx)
    if wa and wb:
        if not (wa <= wb or wb <= wa):
            return False
        if (wa ^ wb) & _QUALIFIER_WORDS:
            return False
    return True


def says_separate(title, texts):
    """Does any of these texts (the new item's own title, note, or the
    sentences of its emails that speak of it) say it is a separate thing?"""
    return any(_SEPARATE_RE.search(str(t or '')) for t in texts)


def _item_sentences(rec, corpus, ctx):
    """The sentences of the emails behind a new item that share a distinctive
    word with its title, plus its title and note."""
    out = [rec.get('title') or '', rec.get('note') or '']
    for mid in rec.get('sources') or []:
        msg_ = corpus.get(mid) if corpus else None
        if not msg_:
            continue
        sents = [x for x in _SENTENCE_SPLIT_RE.split(msg_text(msg_)) if x.strip()]
        for i, sent in enumerate(sents):
            if _shares_title_word(rec.get('title') or '', sent, ctx):
                # "This is a separate form from the one you returned." names no
                # word of the item itself: the sentences next to one that does count.
                out.extend(sents[max(0, i - 1):i + 2])
    return out


def _same_as_ok(target, a, ctx, corpus=None, mmap=None):
    """A same-as decision folds a new mention into an existing item and drops
    the new one. It is accepted only when it is plainly the same thing: the
    same kind (an event and a to-do about it are two items), the same
    obligation, the same kid, the same occurrence (the dates do not
    disagree), and evidence: a quote in a real message that names the item
    or sits in its thread. Uncertain means separate."""
    if not target:
        return False
    k1, k2 = (target.get('kid') or ''), (a.get('kid') or '')
    if k1 and k2 and k1 != k2 and 'Family' not in (k1, k2):
        return False
    t_kind, a_kind = target.get('kind'), a.get('kind')
    if not t_kind or not a_kind or t_kind != a_kind:
        return False
    # Same kind, same kid, same day or thread is not enough: what the two
    # NAME must agree.
    if not same_thing_words(target.get('title'), a.get('title'), ctx):
        return False
    if says_separate(a.get('title'), [a.get('title'), a.get('note')]
                     + _item_sentences({'title': a.get('title'), 'sources': a.get('_msgs') or []}, corpus, ctx)):
        return False
    if t_kind == 'todo':
        tk, ak = title_kinds(target.get('title')), title_kinds(a.get('title'))
        if tk and ak and not (tk & ak):
            return False
    w1 = _weekday_of(fact_value(target, 'start'))
    w2 = _weekday_of(a.get('start'))
    if w1 is not None and w2 is not None and w1 != w2:
        return False
    s1, s2 = fact_value(target, 'start'), a.get('start')
    if s1 and s2 and s1 != s2:
        return False
    dl = a.get('deadline') if isinstance(a.get('deadline'), dict) else {}
    d1, d2 = fact_value(target, 'deadline'), (dl or {}).get('date')
    if d1 and d2 and d1 != d2:
        return False
    if corpus is None or mmap is None:
        return True
    # A title with nothing distinctive in it ("RSVP") is tied only by words
    # of the item in the quote, never by sitting in the same thread.
    bare = not _twin_words(target.get('title'), ctx) or not _twin_words(a.get('title'), ctx)
    for ev in (a.get('evidence') or {}).values():
        if not isinstance(ev, dict):
            continue
        m = corpus.get(mmap.get(ev.get('m')))
        ok, _why = quote_ok(ev.get('q'), m)
        if not ok or m.get('ours'):
            continue
        sentence = sentence_around(ev.get('q'), m) or str(ev.get('q') or '')
        if says_separate(a.get('title'), [sentence]) and _shares_title_word(a.get('title') or '', sentence, ctx):
            return False
        if bare:
            if _shares_title_word(target.get('title') or '', f"{sentence} {m.get('subject', '')}", ctx):
                return True
        elif tied_to_item(target, m, ev.get('q'), ctx, corpus):
            return True
    return False


_CLOSE_STATUS_RE = re.compile(
    r"\b(?:done|completed?|received|submitted|paid|registered|confirmed|"
    r"confirmation of your|registration confirmation|confirmation for|"
    r"payment (?:received|made|processed|complete)|registration (?:is )?(?:complete|confirmed|received)|"
    r"you(?:'re| are) (?:all set|registered|confirmed|signed up|enrolled)|all set|closed|sold out|"
    r"(?:is|are|now|already) full|at capacity|"
    r"filled|signed up|enrolled|booked|reserved|rsvp'?d|"
    r"(?:rsvp|reply|response|form|order|payment|registration)\b[^.!?]{0,30}\b(?:has|have|was|were|is)\b[^.!?]{0,15}"
    r"\b(?:been )?(?:sent|received|recorded|processed|complete|submitted)|"
    r"(?:you|we)(?:'ve| have)? (?:replied|responded|received your)|replied (?:yes|no)|received your|"
    r"order (?:is )?complete|got it|"
    r"thank(?:s| you) for (?:your |the )?(?:rsvp|registration|payment|response|reply|form|submitting|"
    r"signing|sending|order)|no longer needed|already (?:did|done|sent|paid|signed|returned)|"
    r"is over|has ended)\b", re.I)
# Opting out is a status too ("not interested" is the status itself, so a
# negation does not cancel it).
_OPTOUT_RE = re.compile(r"\b(?:unsubscribe\w*|remove me|not interested)\b", re.I)
# A negation, a request or a promise of something later governs a status word
# in the same clause: "not yet received", "please pay", "will follow once we get".
_NEGATION_RE = re.compile(
    r"\b(?:not|never|yet to|still (?:need|waiting|owe)\w*|missing|outstanding|pending|waiting (?:for|on)|"
    r"will follow|will be|to be|should be|must be|needs? to be|once|if|until|unless|please|kindly|"
    r"reminder to|remember to|don't forget|make sure)\b|n't\b", re.I)
# Her own sent reply is the action: it needs a reply-shaped word, and the tie
# to the item below.
_OWNER_REPLY_RE = re.compile(
    r"\b(?:yes|yep|yeah|sure|we(?:'ll| will|'d)|i(?:'ll| will|'d)|will|would|can|count (?:us|me) in|attend\w*|"
    r"coming|come|going|there|sorry|unable|decline\w*|regret|can't|cannot|sent|attached|signed|submitted|"
    r"paid|done|confirm\w*|register\w*|booked|thank(?:s| you)|unsubscribe\w*|remove me|"
    r"not interested)\b", re.I)
_CLAUSE_SPLIT_RE = re.compile(r"[.!?;\n]|\b(?:but|however|although)\b", re.I)
_CANCEL_STATUS_RE = re.compile(
    r"\b(?:cancel\w*|postpon\w*|called off|no longer (?:happening|being held|taking place)|"
    r"(?:will )?not (?:be )?(?:held|happening|taking place))\b", re.I)
# "not cancelled", "isn't canceled", "has not been cancelled", "no cancellation",
# "never postponed": a negation within a few words before the word.
_CANCEL_NEGATED_RE = re.compile(
    r"\b(?:not|never|no|isn'?t|aren'?t|wasn'?t|weren'?t|won'?t|hasn'?t|haven'?t|hadn'?t|doesn'?t|don'?t|didn'?t|"
    r"without|nothing)\b(?:\W+\w+){0,3}?\W+(?:cancel\w*|postpon\w*|called off)\b", re.I)
# Hedged or conditional: not an announcement.
_CANCEL_HEDGE_RE = re.compile(
    r"\b(?:if|unless|in case|in the event|may|might|could|possibl\w*|potential\w*|"
    r"whether|rumou?r\w*|policy|fees?)\b", re.I)
_FUTURE_RE = re.compile(
    r"\b(?:i(?:'ll| will)|we(?:'ll| will)|will|going to|gonna|plan(?:ning)? to|about to|tomorrow|tonight|later|soon|"
    r"shortly|next (?:week|month|day)|this (?:weekend|afternoon|evening)|once|after|when i|by (?:friday|monday|"
    r"tuesday|wednesday|thursday|saturday|sunday|the end of))\b", re.I)
# "today" / "this morning" is a promise only when no past-tense completion
# word is in the clause ("I sent the form in the backpack today" is done;
# "I will send it today" is caught by "will" above). Used where a clause has
# no past-tense completion word to lean on.
_TODAY_RE = re.compile(r"\b(?:today|this morning)\b", re.I)
_PROMISE_TO_ANSWER_RE = re.compile(
    r"\b(?:will|'ll|going to|let me|i need to|we need to|i have to|we have to|hold on|stay tuned)\b"
    r"(?:\W+\w+){0,3}?\W+(?:reply|respond|get back|let you know|rsvp|check|confirm|figure|see|ask|talk)\b", re.I)
_RSVP_ANSWER_RE = re.compile(
    r"\b(?:yes|yep|yeah|sure|we(?:'ll| will|'d) (?:be there|attend|come|love)|will (?:be there|attend|come)|"
    r"count (?:us|me) in|coming|attend\w*|see you|can'?t make it|cannot make it|unable|decline\w*|regret|"
    r"sorry|we'?d love|love to|happy to|no thanks|not able|won'?t be able)\b", re.I)
_DECLINE_PHRASES_RE = re.compile(
    r"\b(?:can'?t|cannot|won'?t|unable to|not able to) (?:make it|come|attend|be there|be able)\b|"
    r"\bnot (?:coming|attending)\b|\bno thanks\b", re.I)
_PAST_DONE_RE = re.compile(
    r"\b(?:sent|attached|attaching|signed|submitted|paid|done|completed?|registered|booked|returned|filled|"
    r"enrolled|ordered|reserved|turned in|handed in|dropped off|mailed|venmo(?:ed)?)\b", re.I)


# Reported speech or a rumour: the quote repeats what somebody said, it does
# not announce it.
_REPORTED_RE = re.compile(
    r"\b(?:heard|hearing|hear|rumou?rs?|rumou?red|word is|is it true|are you saying|people (?:are )?(?:say|saying)|"
    r"some (?:families|parents|people)|reportedly|supposedly|apparently|may be|might be|could be|"
    r"if|unless|in case)\b", re.I)
# Elsewhere in the same email: the thing is NOT cancelled.
_STILL_ON_RE = re.compile(
    r"\b(?:still on|still (?:going|happening|taking place|scheduled|a go)|will (?:still )?go ahead|"
    r"going ahead|goes ahead|is happening|will (?:still )?(?:be )?(?:held|happen|take place)|"
    r"is (?:on|a go)|are (?:on|a go)|as planned|as scheduled|proceeds?)\b", re.I)
_SENTENCE_SPLIT_RE = re.compile(r"[.!?\n]")


def _says_cancelled(q, m=None, item=None, ctx=None):
    """The quote announces a cancellation: a cancel word in a clause that does
    not negate it ("not cancelled"), hedge it ("if it rains it may be
    cancelled") or only mention a policy. Given the message and the item, it
    also reads the quote in its sentence: reported speech or a rumour is not
    an announcement, and the same email saying elsewhere that the item is
    "not cancelled" / "still on" settles it the other way."""
    announced = False
    for clause in _CLAUSE_SPLIT_RE.split(q):
        if not _CANCEL_STATUS_RE.search(clause):
            continue
        if _CANCEL_NEGATED_RE.search(clause) or _CANCEL_HEDGE_RE.search(clause):
            continue
        announced = True
        break
    if not announced:
        return False
    if m is None:
        return True
    sentence = sentence_around(q, m) or ''
    if sentence and _REPORTED_RE.search(sentence):
        return False
    title = (item or {}).get('title') or ''
    for sent in _SENTENCE_SPLIT_RE.split(msg_text(m)):
        if not sent.strip() or norm(q) in norm(sent):
            continue
        negated = _CANCEL_NEGATED_RE.search(sent) or _STILL_ON_RE.search(sent)
        if not negated:
            continue
        # the denial must be about this item (it may say "it" and name the item
        # in the same sentence, or sit in a message about nothing else)
        if not title or ctx is None or _shares_title_word(title, sent, ctx) \
                or _shares_title_word(title, m.get('subject', ''), ctx):
            return False
    return True


def _kinds_of_quote(q, m, ctx=None):
    """The obligation kinds a closing quote speaks of: its own words and its
    sentence; the message subject only when those name no kind at all (a
    bare "Received, thanks." in a "Re: Permission slip" thread)."""
    sentence = sentence_around(q, m) or ''
    kinds = evidence_kinds(f'{q} {sentence}')
    if not kinds:
        kinds = evidence_kinds(m.get('subject', '') if m else '')
    return kinds


def _kind_matches(item, q, m):
    """A closing quote must speak of the same KIND of obligation as the
    item (form / payment / registration / rsvp). Items whose title names no
    kind ("Bring snacks") are judged by the tie alone."""
    want = title_kinds(item.get('title'))
    if not want:
        return True
    return bool(want & _kinds_of_quote(q, m))


# An RSVP is answered by an attendance answer about the event, nothing less:
# a question ("What time does the party start?"), an acknowledgment ("Got it,
# thanks"), a hedge or a promise of later leaves it open.
_STRICT_RSVP_TITLE_RE = re.compile(r"\b(?:rsvp\w*|respond\w*|confirm (?:your )?attendance|attend\w*)\b", re.I)
_QUESTION_OPEN_RE = re.compile(
    r"^\W*(?:what|when|where|which|who|whom|whose|why|how|is|are|was|were|does|do|did|can|could|will|would|"
    r"should|shall|may)\b(?![\u2019'])", re.I)
_HEDGE_RE = re.compile(
    r"\b(?:maybe|might|perhaps|not sure|unsure|probably|hopefully|depends|tbd|we'?ll see|let (?:you|us|me) know|"
    r"get back to|check (?:with|on|our|my)|try to|if we can|if possible|not certain|possibly)\b", re.I)
_ATTEND_YES_RE = re.compile(
    r"\b(?:yes|yep|yeah|we(?:'ll| will|'d) (?:be there|attend|come|love to)|(?:i|we)(?:'ll| will) be there|"
    r"will (?:be there|attend|come)|count (?:us|me) in|(?:we(?:'re| are)|i(?:'m| am)) (?:coming|attending|in)|"
    r"see you there|(?:we|i) can (?:make it|come|attend))\b", re.I)
_ATTEND_NO_RE = re.compile(
    r"\b(?:(?:can'?t|cannot|won'?t|unable to|not able to) (?:make it|come|attend|be there|be able)|"
    r"not (?:coming|attending|able to attend)|regretfully|regret to|decline\w*|no thanks|sadly we)\b", re.I)
_ACK_RE = re.compile(r"\b(?:thanks?|thank you|got it|received|noted|ok(?:ay)?|sounds good|great)\b", re.I)


def is_question_text(q, m=None):
    """A literal question: the quote or its sentence carries a question mark,
    or the sentence opens with an interrogative word."""
    sentence = (sentence_around(q, m) if m else '') or ''
    # the opening word is the SENTENCE's (an excerpt that starts at "can't" is not asking anything)
    return '?' in str(q or '') or '?' in sentence or bool(_QUESTION_OPEN_RE.search((sentence or str(q or '')).strip()))


_RECEIPT_ACK_RE = re.compile(
    r"\b(?:received|got (?:it|your|the|this)|noted|acknowledg\w*|saw your|read your)\b", re.I)
# Said-yes-to-attending phrases that need more than a bare "yes".
_ATTEND_STRONG_RE = re.compile(
    r"\b(?:we(?:'ll| will|'d) (?:be there|attend|come|love to)|(?:i|we)(?:'ll| will) be there|"
    r"will (?:be there|attend|come)|count (?:us|me) in|(?:we(?:'re| are)|i(?:'m| am)) (?:coming|attending|in)|"
    r"see you there|(?:we|i) can (?:make it|come|attend))\b", re.I)
_CONDITIONAL_RE = re.compile(r"\b(?:if|unless|depending|assuming|provided|as long as|only if)\b", re.I)
_LET_ME_KNOW_IF_RE = re.compile(
    r"\b(?:let (?:me|us) know|tell (?:me|us)|call (?:me|us)|reach out|feel free)\b[^.!?]*?\bif\b[^.!?]*", re.I)


_SENTENCE_SPLIT_RE = re.compile(r'(?<=[.!?])\s+|\n+')
_LATER_CONDITION_RE = re.compile(r"\b(?:only if|unless|depending on|assuming|provided that|as long as)\b", re.I)
_ATTENDANCE_WORDS_RE = re.compile(
    r"\b(?:plans?|schedule|calendar|work(?:s|ed)? out|allow\w*|permit\w*|weather|make it|come|coming|attend\w*|"
    r"there|free|available|go(?:ing)?)\b", re.I)


# A question that is itself a condition on the answer: "Can I check with my
# husband first?", "Let me ask the sitter, ok?", "Can we let you know Friday?".
# A question about the party ("Maybe we can carpool?") is not one.
_QUALIFYING_QUESTION_RE = re.compile(
    r"\b(?:check|ask|confirm|clear|run (?:it|this) by|talk(?:ing)? (?:to|with)|speak(?:ing)? (?:to|with)|"
    r"see if|find out|make sure)\b[^?]*?\b(?:first|before|husband|wife|partner|spouse|boss|manager|sitter|"
    r"babysitter|work|schedule|calendar|plans|availability|my mom|my dad|grandma|grandpa)\b|"
    r"\b(?:let (?:you|us|me) know|get back to you|decide|confirm)\b[^?]*?\b(?:later|tomorrow|friday|monday|"
    r"tuesday|wednesday|thursday|saturday|sunday|next week|this week|soon|first|before)\b|"
    r"\b(?:can|could|may|might) (?:i|we)\b[^?]*?\b(?:first|think about it|get back|decide later)\b", re.I)


# A question about the ANSWER itself (its firmness, timing or confirmation) or about
# what must happen before it can be given. A question about the party ("Is there
# parking?", "Can we bring a salad?") is logistics and takes nothing back.
_ANSWER_TOPIC_RE = re.compile(
    r"\b(?:(?:firm|final|definite|definitive|exact|official)\s+(?:answer|reply|response|yes|no|count|number)|"
    r"(?:answer|reply|respond|response|confirm|confirmation|decide|decision|commit|commitment|rsvp)\w*|"
    r"let (?:you|us|me) know|get back to|hear (?:from|back)|"
    r"(?:after|once|until|when|before) (?:we|i) (?:hear|check|know|talk|find out|see|ask|decide|figure)|"
    r"check(?:ing)? (?:with|on)|ask(?:ing)? (?:my|the|our)|talk(?:ing)? (?:to|with)|find(?:ing)? out)\b", re.I)


# A question in the family's reply is a plain logistics question only when it is
# one of these: parking, what to bring, when or where, who may come, what to
# wear. Any OTHER question is unproven, and an unproven question keeps the RSVP
# open: "Would it be okay to leave this tentative?" is no answer.
_LOGISTICS_QUESTION_RE = re.compile(
    r"\b(?:park\w*|bring\w*|salad|food|dish|snacks?|drinks?|dessert|gifts?|presents?|carpool\w*|rides?|"
    r"directions?|address|location|where|what time|when (?:should|do|does|is|are|will)|arrive|start\w*|begin\w*|end|ends|finish\w*|dress(?: code)?|wear|"
    r"attire|siblings?|brothers?|sisters?|kids|children|strollers?|allerg\w*|head ?count|how long|cost|fee)\b", re.I)
# Words that make a sentence tentative whatever else it says; a logistics question
# that carries one is not logistics. "maybe"/"try" are left to the statement test
# (below), so "Maybe we can carpool?" stays a question about the party.
_TENTATIVE_RE = re.compile(
    r"\b(?:tentative\w*|penc[il]\w*|hold(?:ing)?\s+(?:a\s+|the\s+|our\s+|us\b|this\b|it\b|my\b|spot|place|open)|"
    r"on hold|until|settle[sd]?|settling|plans?|hopefully|hoping|might|may change|keep (?:this|it) open)\b", re.I)


def _reply_takes_back(q, m, conditional=True):
    """Does ANY sentence of the whole reply the quote sits in condition or
    defer the attendance decision? "Yes, we will come. But only if our plans
    work out." and "Yes." / "I need to check our plans first." both do,
    whichever sentence or line the quote was cropped from, and so does a
    question that asks leave to check first ("Can I check with my husband
    first?"). A question asked of the host ("Maybe we can carpool?") conditions
    nothing. A reply too long to read in full is never complete: what was not
    read may take the answer back."""
    if not m:
        return False
    if not reply_head_complete(m):
        return True
    head = reply_head(m)
    if not head or norm(q) not in norm(head):
        return False
    head = _LET_ME_KNOW_IF_RE.sub(' ', head)
    for sent in _SENTENCE_SPLIT_RE.split(head):
        sent = sent.strip()
        if not sent:
            continue
        if '?' in sent:
            if _QUALIFYING_QUESTION_RE.search(sent) or _ANSWER_TOPIC_RE.search(sent) or _TENTATIVE_RE.search(sent):
                return True
            if _LOGISTICS_QUESTION_RE.search(sent):
                continue
            return True                  # an unrecognised question is unproven, so the RSVP stays open
        if _HEDGE_RE.search(sent) or _PROMISE_TO_ANSWER_RE.search(sent) or _TENTATIVE_RE.search(sent):
            return True
        if conditional and (_LATER_CONDITION_RE.search(sent)
                            or (re.match(r"(?:but\W+)?(?:if|unless)\b", sent, re.I)
                                and _ATTENDANCE_WORDS_RE.search(sent))):
            return True
    return False


_THIRD_PARTY_ANSWER_RE = re.compile(
    r"\b(?:said|says|saying|told|tells|replied|replies|responded|answered|agreed|confirmed|confirms)\b", re.I)
_ANSWER_WORD_RE = re.compile(
    r"\b(?:yes|yep|yeah|no|nope|will|would|can|come|coming|attend\w*|going|there|join\w*|make it|count)\b|'ll\b", re.I)
_HOUSEHOLD_ANSWER_RE = re.compile(
    r"\b(?:we|i|us|our|my|me)\b|\bnames?\b|'ll\b|'re\b|'m\b", re.I)


def _answer_actor_problem(text, names=()):
    """Somebody else ANSWERED ("The teacher said yes", "Sarah's mom says they
    will be there"): the subject words before the verb of saying, with the
    household's own words and registered names set aside, when that clause
    carries an answer word. '' when no clause attributes an answer to anyone
    but the household."""
    allowed = _ACTOR_FILLER | {norm(n) for n in names} | {norm(n) + "'s" for n in names}
    for clause in re.split(r"[.;:!?\n]|\s-\s", str(text or '')):
        for hit in _THIRD_PARTY_ANSWER_RE.finditer(clause):
            if not _ANSWER_WORD_RE.search(clause[hit.end():]):
                continue
            words = re.findall(r"[a-z]+(?:'s)?", clause[:hit.start()].lower())
            for at_, w in reversed(list(enumerate(words))):
                if w in _CLAUSE_JOINERS:
                    words = words[at_ + 1:]
                    break
            pre = [w for w in words[-4:] if w not in allowed]
            if pre:
                return ' '.join(pre)
    return ''


def _reply_other_actor(q, m, names=()):
    """Resolve the COMPLETE fresh reply, not the sentence the quote was cropped
    from: when any clause of it gives attendance or an answer for somebody who
    is not the household (the teacher, a friend, a nanny) and no clause gives
    the household's own answer, the reply is not the family's RSVP. A reply
    that gives both ("Yes, we'll be there. The teacher will come too.") is."""
    if not m:
        return False
    head = reply_head(m)
    if not head or norm(q) not in norm(head):
        return False
    if not (_attendance_actor_problem(head, names) or _answer_actor_problem(head, names)):
        return False
    for clause in re.split(r"[.;:!?\n]|\s-\s", head):
        explicit = re.search(r"\b(?:we|i|us|our|my|me)\b|'ll\b|'re\b|'m\b", clause, re.I) or \
            any(re.search(r'\b' + re.escape(norm(n)) + r'\b', norm(clause)) for n in names)
        if explicit and (_ATTEND_STRONG_RE.search(clause) or _ATTEND_NO_RE.search(clause)) \
                and not _attendance_actor_problem(clause, names) and not _answer_actor_problem(clause, names):
            return False
    return True


def _statement_blocks_answer(q, m, conditional=True):
    """The whole statement around an RSVP quote takes the answer back or is
    not one: a hedge, a promise to answer later, an "if", or an
    acknowledgment of receipt with no attendance in it ("Yes, I received your
    message"). Returns True when it does."""
    stmt = (statement_around(q, m) if m else '') or q
    text = stmt if norm(q) in norm(stmt) else f'{q} {stmt}'
    # "please let us know if there is anything to bring" asks the host something; it hedges nothing
    text = _LET_ME_KNOW_IF_RE.sub(' ', text)
    if _HEDGE_RE.search(text) or _PROMISE_TO_ANSWER_RE.search(text):
        return True
    if m and _reply_takes_back(q, m, conditional):
        return True
    if conditional and _CONDITIONAL_RE.search(text):
        return True
    if _RECEIPT_ACK_RE.search(text) and not _ATTEND_STRONG_RE.search(text) and not _ATTEND_NO_RE.search(text):
        return True
    return False


# The verb phrase of an attendance statement, WITHOUT its subject ("will come",
# "'ll be there", "cannot attend", "is coming"): the words just before it say
# who is coming.
_ATTEND_VERB_RE = re.compile(
    r"(?:'ll|'re|'m|\b(?:will|would|can|could|cannot|can't|won't|am|is|are|unable to|not able to)\b)"
    r"\s*(?:not\s+)?(?:be\s+)?(?:able\s+to\s+)?"
    r"(?:come|coming|attend\w*|make it|be there|join(?:ing)?)\b|"
    r"\bnot (?:coming|attending|going)\b", re.I)
_CLAUSE_JOINERS = frozenset('and but so because since that then while though as when if'.split())
_ACTOR_FILLER = frozenset((
    'yes yep yeah no nope sorry unfortunately sadly thanks thank you so much but also definitely absolutely '
    'certainly sure really just still hopefully well ok okay oh hi hello dear actually regretfully hey there '
    'and the both all of we i us our my me myself family kids children husband wife partner spouse girls boys '
    'daughter son twins').split())


def _attendance_actor_problem(text, names=()):
    """Who is coming? "The teacher cannot attend Maya's party." and "Sarah
    will come." are somebody else's attendance, not the family's answer.
    Returns the offending subject words, or '' when every attendance
    statement in the text is the family's (we / I / us / my family / a
    registered child / no stated subject at all). Judged clause by clause
    over the whole text, never the first match only."""
    allowed = _ACTOR_FILLER | {norm(n) for n in names} | {norm(n) + "'s" for n in names}
    low = str(text or '')
    for clause in re.split(r"[.,;:!?\n]|\s-\s", low):
        for hit in _ATTEND_VERB_RE.finditer(clause):
            # the subject: the few words right before the verb, after the last joining word
            # ("... received your invitation and we will be there" -> "we")
            words = re.findall(r"[a-z]+(?:'s)?", clause[:hit.start()].lower())
            for at_, w in reversed(list(enumerate(words))):
                if w in _CLAUSE_JOINERS:
                    words = words[at_ + 1:]
                    break
            pre = [w for w in words[-4:] if w not in allowed]
            if pre:
                return ' '.join(pre)
    return ''


def owner_answers_rsvp(q, m=None, names=()):
    """Her own sent words are an attendance answer: yes, no, we'll be there,
    can't make it, count us in. Never a question, an acknowledgment, a hedge
    or a promise to answer later, judged on the WHOLE statement the quote
    sits in ("Maybe yes, but I need to check our plans" is not a yes), and
    never somebody else's attendance ("The teacher cannot attend", "Sarah
    will come"): the answer is the household's or a registered child's."""
    if is_question_text(q, m):
        return False
    if _statement_blocks_answer(q, m):
        return False
    sentence = (sentence_around(q, m) if m else '') or ''
    text = sentence if sentence and norm(q) in norm(sentence) else f'{q} {sentence}'.strip()
    if _attendance_actor_problem(f'{q}. {text}', names) or _answer_actor_problem(f'{q}. {text}', names):
        return False
    if _reply_other_actor(q, m, names):
        return False
    if _ATTEND_NO_RE.search(text):
        return True
    return bool(_ATTEND_YES_RE.search(text)) and not re.search(r"\b(?:not|never|no longer)\b|n't\b", text, re.I)


def _says_done(q, owner, item=None, m=None, names=()):
    """Does the quote SAY the thing is done? A status word counts only in a
    clause with no negation, request or promise of something later. Her own
    reply is the action for an RSVP or a reply (even "we'll be there"), but
    for anything else it must say the thing was DONE: "I will send the form
    next week" is a promise, not a completion."""
    if _OPTOUT_RE.search(q):
        return True
    if owner:
        want = title_kinds((item or {}).get('title')) if item else set()
        if 'rsvp' in want:
            if _STRICT_RSVP_TITLE_RE.search((item or {}).get('title') or ''):
                return owner_answers_rsvp(q, m, names)
            if is_question_text(q, m) and '?' in q:
                return False
            # (a reply that offers a time "if that works" is still her answer to a reply-to-pick-a-time)
            if _statement_blocks_answer(q, m, conditional=False) or _reply_other_actor(q, m, names):
                return False
            answer = _DECLINE_PHRASES_RE.sub(' ', q)
            return not _PROMISE_TO_ANSWER_RE.search(q) and not re.search(r"\b(?:not|never|no longer)\b|n't\b", answer, re.I)
        for clause in _CLAUSE_SPLIT_RE.split(q):
            if _PAST_DONE_RE.search(clause) and not _FUTURE_RE.search(clause) \
                    and not _NEGATION_RE.search(clause):
                return True
        if want or item is None:
            return False
        # an item whose title names no kind: a reply-shaped word, but no promise of later
        return bool(_OWNER_REPLY_RE.search(_ACK_RE.sub(' ', q))) and not _FUTURE_RE.search(q) \
            and not _TODAY_RE.search(q) and not _PROMISE_TO_ANSWER_RE.search(q)
    # a status quoted out of a sentence that says it has NOT happened is no status
    stmt = (statement_around(q, m) if m else '') or ''
    if stmt and _NOT_RECEIVED_RE.search(stmt):
        return False
    for clause in _CLAUSE_SPLIT_RE.split(q):
        if _CLOSE_STATUS_RE.search(clause) and not _NEGATION_RE.search(clause):
            return True
    return False


def kids_named(text, ctx):
    """The registered kids a text names, by name or nickname."""
    low = norm(re.sub(r'([a-z])([A-Z])', r'\1 \2', str(text or '')))
    out = set()
    for n in ctx.names:
        if any(re.search(r'\b' + re.escape(a) + r'\b', low) for a in ctx.kid_aliases(n)):
            out.add(norm(n))
    return out


def _same_obligation_siblings(item, store, ctx):
    """Other OPEN items that are the same obligation as this one (same kind
    of ask, same thing by title) for another kid or none."""
    mine = norm(item.get('kid'))
    out = []
    for other in (store.get('items') or {}).values():
        if other is item or other.get('id') == item.get('id') or other.get('status') != 'open':
            continue
        if norm(other.get('kid')) == mine:
            continue
        if (title_kinds(item.get('title')) & title_kinds(other.get('title'))
                or not (title_kinds(item.get('title')) or title_kinds(other.get('title')))) \
                and same_thing_words(item.get('title') or '', other.get('title') or '', ctx):
            out.append(other)
    return out


_SEPARATE_CLAUSE_RE = re.compile(r";|:|\b(?:but|however|while|whereas|although|though|except|other than|and then)\b", re.I)
_STILL_PENDING_RE = re.compile(
    r"\b(?:needs?|needed|still|missing|not|yet|haven'?t|hasn'?t|isn'?t|aren'?t|waiting|outstanding|remaining|"
    r"until|will|should|must|please|to (?:submit|send|return|sign|bring|pay)|follow\w*|late|overdue|"
    r"incomplete|pending|only)\b|n't\b", re.I)


def _children_done_together(q, m):
    """A receipt that names several children is proof for each of them only
    when it is ONE statement about all of them as a group ("The museum
    permission forms for Jack and Lucie have been received."): no second
    clause, and no word anywhere in the sentence that leaves one of them
    still owing something ("Jack's is received; Lucie needs to submit hers")."""
    stmt = sentence_around(q, m) if m else ''
    stmt = stmt if stmt and norm(q) in norm(stmt) else f'{q} {stmt}'
    return not (_SEPARATE_CLAUSE_RE.search(stmt) or _STILL_PENDING_RE.search(stmt))


_COMPLETED_VERB_RE = re.compile(
    r"\b(?:received|submitted|completed|confirmed|paid|signed|registered|returned|turned in|handed in|processed|"
    r"approved|accepted|on file|in hand|got|came in|arrived|is in|are in|been in|all set|done|finished|filed)\b", re.I)
_BOUNDARY_RE = re.compile(r"\s*(?:[;:,]|\band\b|\bbut\b|\bwhile\b|\bwhereas\b|\balthough\b|\bthough\b|"
                          r"\bhowever\b|\bexcept\b|&)\s*", re.I)


_SUBJECT_VERB_RE = (r"(?:\s+(?:also|then|just|already|later|finally)\b)?\s+(?P<verb>received|got|signed|returned|"
                    r"submitted|completed|paid|turned in|handed in|brought|sent|mailed|took|picked up|filled out|"
                    r"filled in|wrote|made|bought|lost|forgot|[a-z]+ed)\b(?P<rest>[^.;!?\n]*)")
_BLANK_COPY_RE = re.compile(r"\b(?:blank|empty|new|another|extra|spare|replacement|unsigned|fresh|duplicate)\b", re.I)
_OBLIGATION_STOP = {'the', 'for', 'and', 'with', 'from', 'this', 'that', 'your', 'return', 'submit', 'turn', 'send',
                    'bring', 'pay', 'sign', 'complete', 'fill', 'give', 'hand', 'drop', 'please', 'out', 'off'}


def _obligation_tokens(item, ctx):
    names = {norm(n) for n in ctx.names} | {norm(a) for n in ctx.names for a in ctx.kid_aliases(n)}
    toks = [_stem(w) for w in re.findall(r"[a-z]{3,}", norm((item or {}).get('title') or ''))
            if w not in _OBLIGATION_STOP and w not in names and w.rstrip('s') not in names]
    return toks


def _says_obligation(rest, toks):
    """Does `rest` (the words after a completed verb) speak of THIS obligation
    ("the museum permission form"), or only stand in for it ("hers", "it")?"""
    if not toks:
        return True
    have = {_stem(w) for w in re.findall(r"[a-z]{3,}", norm(rest))}
    if toks[-1] in have or len(have & set(toks)) >= min(2, len(toks)):
        return True
    return bool(re.match(r"\s*(?:hers|his|theirs|it|them|one)\b", rest, re.I))


def _child_acts_on_this_obligation(text, own, item, ctx):
    """The child named as the SUBJECT of a verb ("Lucie received a blank copy",
    "Lucie signed a birthday card") is done only when that clause is a
    completed verb whose object is this obligation and not a blank or new copy
    of it. A child named only as the form's owner ("the form for Jack and
    Lucie", "Lucie's form") has no verb of her own to check."""
    toks = _obligation_tokens(item, ctx)
    for hit in re.finditer(rf"{own}{_SUBJECT_VERB_RE}", text, re.I):
        rest = hit.group('rest')
        if not _COMPLETED_VERB_RE.search(hit.group('verb')):
            return False
        if _BLANK_COPY_RE.search(rest) or not _says_obligation(rest, toks):
            return False
    return True


def _child_bound_to_completion(stmt, child, ctx, item=None):
    """True when, in the sentence `stmt`, the child's own words carry a
    completed verb ("received", "submitted", "paid"...). The sentence is cut
    at clause boundaries, except that children listed together ("Jack and
    Lucie", "Jack, Lucie & Max") stay one phrase and share the verb they
    share. Every clause that names the child must hold a completed verb and
    nothing still owing; a child named with another action ("sent Lucie a
    blank copy") is not done, and neither is one the sentence does not name."""
    aliases = ctx.kid_aliases(child) if child else []
    kid_names = [a for n in ctx.names for a in ctx.kid_aliases(n)]
    if not aliases or not kid_names:
        return False
    alt = '|'.join(re.escape(a) for a in sorted(set(kid_names), key=len, reverse=True))
    name = rf"(?:\b(?:{alt})\b(?:'s)?)"
    text = str(stmt or '')
    # children listed together become one phrase before the sentence is cut
    text = re.sub(rf"{name}(?:\s*(?:,|&|\band\b)\s*{name})+",
                  lambda mm: re.sub(r"\s*(?:,|&|\band\b)\s*", ' + ', mm.group(0), flags=re.I), text, flags=re.I)
    own = r'\b(?:' + '|'.join(re.escape(a) for a in sorted(set(aliases), key=len, reverse=True)) + r')\b'
    clauses = [c for c in _BOUNDARY_RE.split(text) if c and re.search(own, c, re.I)]
    if not clauses:
        return False
    if not all(_COMPLETED_VERB_RE.search(c) and not _STILL_PENDING_RE.search(c) for c in clauses):
        return False
    return _child_acts_on_this_obligation(text, own, item, ctx)


def participant_ok(item, store, q, m, ctx):
    """A completion or receipt closes the item of the child it names. The
    child is read from the COMPLETE message, nearest words first: the quote,
    then its sentence; else the message's own fresh words (everything above
    any quoted reply: "Your museum permission form has been received.
    Participant: Jack."); else its subject. A layer that names exactly one
    child decides. One that names several without the quote pinning one
    (a subject "Forms for Jack and Lucie") is proof for neither alone.
    Naming a different child does not close the item; naming nobody does not
    when a sibling holds the same obligation (it could be either child's)."""
    roster = {norm(n) for n in ctx.names}
    kid = norm(item.get('kid'))
    if kid not in roster:
        kid = ''
    sibs = _same_obligation_siblings(item, store, ctx)
    # The child is the one the QUOTE names; only when the quote names nobody
    # does the sentence it sits in decide. A receipt sentence that names two
    # children ("We received Jack's form; Lucie needs to submit hers") is
    # proof for the child its own quote pins and for nobody when the quote
    # itself names both.
    named = kids_named(q, ctx)
    if not named:
        named = kids_named(sentence_around(q, m) or '', ctx)
    if len(named) > 1:
        # several children named: the WHOLE sentence must be one receipt, and every child this
        # item answers for must be bound to a completed verb in it (a child named with a
        # different action, "sent Lucie a blank copy", is not done)
        stmt = sentence_around(q, m) if m else ''
        stmt = stmt if stmt and norm(q) in norm(stmt) else f'{q} {stmt}'
        if not _children_done_together(q, m):
            return False
        owed = {kid} if kid in named else (named if not kid else set())
        if not all(_child_bound_to_completion(stmt, c, ctx, item) for c in owed):
            return False
    if not named:
        for layer in (reply_head(m), m.get('subject', '')):
            named = kids_named(layer, ctx)
            if named:
                if len(named) > 1:
                    # several children, and nothing in the quote says which: not proof of any one
                    return False
                break
    if kid:
        if named:
            return kid in named
        return not [o for o in sibs if norm(o.get('kid')) in roster]
    if named:
        # a family-wide item: a receipt for one child that has its own copy of
        # the item is that copy's receipt, not this one's
        return not [o for o in sibs if norm(o.get('kid')) in named]
    return True


def _apply_close(store, a, ref, act, imap, mmap, corpus, ctx, today, log):
    items = store['items']
    iid = imap.get(ref)
    item = items.get(iid)
    if item is None:
        log['rejected'].append((ref, f'{act} of an unknown item'))
        return
    ev = (a.get('evidence') or {}).get('status')
    ev = ev if isinstance(ev, dict) else {}
    q = ev.get('q') if isinstance(ev.get('q'), str) else ''
    label = ev.get('m') if isinstance(ev.get('m'), str) else ''
    m = corpus.get(mmap.get(label))
    ok, why = quote_ok(q, m)
    if ok and m.get('ours'):
        ok, why = False, 'our own letter is never evidence'
    if ok and in_quoted_block(q, m):
        ok, why = False, 'quote is only inside quoted text'
    owner = bool(ok and is_owner_sender(m.get('from'), ctx))
    strict_rsvp = bool(owner and act == 'close' and _STRICT_RSVP_TITLE_RE.search(item.get('title') or ''))
    if ok and owner and act == 'close' and '?' in f"{q} {sentence_around(q, m) or ''}":
        ok, why = False, 'her own question is not an answer'
    if ok and quote_in_question(q, m) and (act == 'cancel' or not owner or strict_rsvp):
        # Her own reply may close a to-do even when it is worded as an offer
        # ("I can chat at 12 if that works"); nobody's question cancels anything.
        ok, why = False, 'a question cannot close or cancel anything'
    if ok:
        # The quote must SAY the thing happened, and be about THIS item.
        if act == 'cancel':
            said = _says_cancelled(q, m, item, ctx)
        else:
            said = _says_done(q, owner, item, m, tuple(ctx.names) + tuple(a for n in ctx.names for a in ctx.kid_aliases(n)))
        if not said:
            ok, why = False, 'the quote does not say it is ' + ('canceled' if act == 'cancel' else 'done')
        elif not tied_to_item(item, m, q, ctx, corpus):
            ok, why = False, 'the quote is not about this item'
        elif act == 'close' and not title_kinds(item.get('title')) and not _shares_title_word(
                item.get('title') or '',
                (sentence_around(q, m) or q) if evidence_kinds(f"{q} {sentence_around(q, m) or ''}")
                else f"{sentence_around(q, m) or q} {m.get('subject', '')}", ctx):
            # An item that names no kind of obligation ("Bring snacks") needs words
            # about it; sitting in its thread is not enough. A sentence that speaks
            # of a definite form / payment / rsvp is about THAT obligation, so the
            # subject cannot lend it to a kindless item (a done-reply about the
            # permission form does not close the trip itself).
            ok, why = False, 'the quote is not about this item (the thread alone is not identity)'
        elif act == 'close' and not _OPTOUT_RE.search(q) and not (
                owner and 'rsvp' in title_kinds(item.get('title'))) and not _kind_matches(item, q, m):
            ok, why = False, ('the quote settles a different kind of obligation '
                              '(a form receipt does not close a payment, an RSVP does not close a form)')
        elif act == 'close' and not _OPTOUT_RE.search(q) and not participant_ok(item, store, q, m, ctx):
            ok, why = False, ('the quote is about a different child (or none, with a sibling holding '
                              'the same obligation)')
    if ok:
        times = [f.get('msg_time') for f in (item.get('facts') or {}).values() if f]
        if times and _utc(m['when']) < min(times):
            ok, why = False, 'the closing email is older than the item'
    if not ok:
        log['rejected'].append((item['title'], f'{act} without valid quote: {why}'))
        return
    if item['status'] in ('hidden',) and act == 'cancel':
        item['resurfaced'] = True
        log['resurfaced'].append(item['title'])
    if item['status'] in ('open', 'hidden', 'expired'):
        item['status'] = 'done' if act == 'close' else 'cancelled'
        item['closed_on'] = today
        item['closed_by'] = 'email'
        item['close_quote'] = {'msg_id': m['id'], 'quote': q, 'msg_time': _utc(m['when'])}
        item.setdefault('history', []).append({'on': today, 'action': act, 'q': q[:160]})
    _add_source(item, m['id'], 'close' if act == 'close' else 'cancel')
    log['closed'].append((item['title'], act, q))


def _exact_duplicate(items, rec):
    for k, it in items.items():
        if it['status'] == 'open' and norm(it['title']) == norm(rec['title']) \
                and (it.get('kid') or '') == (rec.get('kid') or '') \
                and fact_value(it, 'start') == fact_value(rec, 'start') \
                and fact_value(it, 'deadline') == fact_value(rec, 'deadline'):
            return k
    return None


# Words that name the KIND of ask or are filler, never which thing it is about.
_TWIN_STOP = {'the', 'for', 'and', 'to', 'of', 'a', 'an', 'in', 'on', 'at', 'with', 'our', 'your', 'team', 'club',
              'rsvp', 'reply', 'respond', 'register', 'registration', 'sign', 'signup', 'pay', 'payment', 'fee',
              'form', 'submit', 'return', 'complete', 'send', 'by', 'before', 'online', 'please'}
_NOT_RECEIVED_RE = re.compile(
    r"\b(?:(?:not|n't|never|yet to|haven'?t|hasn'?t|didn'?t|did not|have not|has not)\W+(?:\w+\W+){0,2}?"
    r"(?:received|heard|got|gotten|see|seen|come in|arrived)|no (?:rsvp|reply|response|payment|form)s? "
    r"(?:has|have)? ?(?:been )?(?:received|from you)|still (?:need|waiting|missing)|missing your)\b", re.I)


def _twin_words(title, ctx):
    names = {norm(n) for n in ctx.names} | {norm(n) + "'s" for n in ctx.names}
    words = re.findall(r"[a-z]{3,}", norm(title))
    return {_stem(w) for w in words if w not in _TWIN_STOP and w not in names and w + 's' not in names}


def _reworded_twin(old, rec, corpus, ctx):
    """A new item that is a re-wording of a closed one: the same KIND of
    obligation (rsvp / payment / form / registration) and the smaller set of
    distinctive title words inside the larger, with no new date and no email
    saying the earlier one never arrived. The parent's Done or Hide wins."""
    kinds = title_kinds(old.get('title')) & title_kinds(rec.get('title'))
    if not kinds:
        return False
    a, b = _twin_words(old['title'], ctx), _twin_words(rec['title'], ctx)
    if not a or not b or not (a <= b or b <= a):
        return False
    if not same_thing_words(old['title'], rec['title'], ctx):
        return False
    if says_separate(rec['title'], _item_sentences(rec, corpus, ctx)):
        return False
    for fld in ('start', 'deadline'):
        va, vb = fact_value(old, fld), fact_value(rec, fld)
        if va and vb and va != vb:
            return False        # a NEW date is a new ask
    for mid in rec.get('sources', []):
        msg = corpus.get(mid)
        if msg and _NOT_RECEIVED_RE.search(msg_text(msg)):
            return False
    return True


def _closed_twin(items, rec, today, corpus, ctx):
    """A recently closed, hidden or expired item that is exactly this one
    (same title, same day or deadline, same kid -- or this one's kid was
    left blank and no message behind it names a different kid)."""
    floor = (date.fromisoformat(today) - timedelta(days=CLOSED_KEEP_DAYS)).isoformat()
    for k, it in items.items():
        if it['status'] == 'open' or (it.get('closed_on') or '9999') < floor:
            continue
        exact = norm(it['title']) == norm(rec['title']) \
            and fact_value(it, 'start') == fact_value(rec, 'start') \
            and fact_value(it, 'deadline') == fact_value(rec, 'deadline')
        if not exact and not _reworded_twin(it, rec, corpus, ctx):
            continue
        if exact and says_separate(rec['title'], _item_sentences(rec, corpus, ctx)):
            continue
        kid_a, kid_b = (it.get('kid') or ''), (rec.get('kid') or '')
        if kid_a == kid_b:
            return k
        if kid_b == '' and kid_a:
            others = [n for n in ctx.names if norm(n) != norm(kid_a)]
            text = ' '.join(norm(msg_text(corpus[m])) for m in rec.get('sources', []) if m in corpus)
            if not any(re.search(r'\b' + re.escape(norm(n)) + r'\b', text) for n in others):
                return k
    return None


def _flag_possible_dup(items, rec, ctx, log):
    tw = _title_tokens(rec['title'], ctx)
    for k, it in items.items():
        if it['status'] != 'open' or k == rec['id']:
            continue
        shared = tw & _title_tokens(it['title'], ctx)
        same_day = fact_value(it, 'start') and fact_value(it, 'start') == fact_value(rec, 'start')
        if (it.get('kid') or '') == (rec.get('kid') or '') and (len(shared) >= 2 or same_day):
            rec.setdefault('flags', {}).setdefault('possible_dup', []).append(k)
            log['possible_dup'].append((rec['title'], it['title']))
            return


def _build_item(store, a, old, iid, mmap, corpus, ctx, today, log, event_days=None):
    """One new or updated item, every fact checked. Returns the record."""
    title = str(a.get('title') or (old or {}).get('title') or '').strip()[:140]
    if not title:
        log['rejected'].append((a.get('ref'), 'item without a title'))
        return None
    evs = a.get('evidence') or {}
    dl = a.get('deadline') if isinstance(a.get('deadline'), dict) else {}
    values = {'start': a.get('start'), 'end': a.get('end'), 'time': a.get('time'),
              'place': a.get('place'), 'deadline': (dl or {}).get('date'),
              'repeat': a.get('repeat') or None}
    old_facts = (old or {}).get('facts') or {}
    facts = {}
    certainty = a.get('certainty') or (old or {}).get('certainty') or 'confirmed'
    note = a.get('note') if a.get('note') is not None else (old or {}).get('note')
    moves = list((old or {}).get('moves') or [])
    flags = dict((old or {}).get('flags') or {})
    conflicts = dict(flags.get('conflicts') or {})
    for fld in FACT_FIELDS:
        val = values[fld]
        old_rec = old_facts.get(fld)
        if val in (None, '', [], {}):
            facts[fld] = old_rec            # a newer message that leaves a fact out does not erase it
            continue
        if old_rec and old_rec.get('value') == val:
            facts[fld] = old_rec            # unchanged: already verified when it was stored
            if fld in conflicts:
                # A newer email that states the old value again, in words about
                # this item, settles the disagreement.
                ok_c, _w, rec_c = check_fact(fld, val, evs.get(fld), corpus, mmap, ctx, title=title, event_days=event_days, new_item=(old is None and not a.get('event_of')))
                src_c = corpus.get((rec_c or {}).get('msg_id')) or {}
                if ok_c and rec_c and not _older(rec_c, {'msg_time': conflicts[fld].get('msg_time') or ''}) \
                        and tied_to_item(old, src_c, rec_c['quote'], ctx, corpus, allow_day=True, move=True):
                    facts[fld] = rec_c
                    conflicts.pop(fld, None)
            continue
        ok, why, rec = check_fact(fld, val, evs.get(fld), corpus, mmap, ctx, title=title, event_days=event_days, new_item=(old is None and not a.get('event_of')))
        if not ok:
            if old_rec:
                log['rejected'].append((title, f'{fld} change rejected ({why}); kept the old value'))
                facts[fld] = old_rec
            else:
                log['blanked'].append((title, fld, val, why))
                facts[fld] = None
            if why.startswith('weekday'):
                certainty = 'planned'
                note = (note + ' ' if note else '') + 'The email\'s weekday and date disagree.'
            continue
        if old_rec:
            if _older(rec, old_rec):
                log['rejected'].append((title, f'{fld} change cites an OLDER email; kept old'))
                facts[fld] = old_rec
                continue
            # A move counts as stated only when the quote itself says so (the
            # reader's own "moved" claim is not evidence), and a changed fact
            # must come from words about THIS item.
            src_msg = corpus.get(rec['msg_id']) or {}
            tied = tied_to_item(old, src_msg, rec['quote'], ctx, corpus, allow_day=True, move=True)
            stated = bool(MOVE_WORDS.search(rec['quote']))
            if fld == 'repeat' and not tied:
                log['rejected'].append((title, 'repeat change is not tied to this item; kept old'))
                facts[fld] = old_rec
                continue
            if fld in ('start', 'end', 'time', 'place', 'deadline') and not (stated and tied):
                facts[fld] = old_rec
                if _names_other_item(old, store, src_msg, rec['quote'], ctx) or names_foreign_event(
                        title, f"{rec['quote']} {sentence_around(rec['quote'], src_msg) or ''}"):
                    # The words are about a different item: nothing to say about this one.
                    log['rejected'].append((title, f'{fld} change is about another item; kept old'))
                    continue
                certainty = 'planned'
                if tied:
                    # A newer email about THIS item gives a different value without
                    # saying it moved: the old value must not keep showing as current.
                    conflicts[fld] = {'old': old_rec.get('value'), 'new': val, 'msg_id': rec['msg_id'],
                                      'msg_time': rec.get('msg_time'), 'on': today}
                    log['conflicts'].append((title, fld, old_rec.get('value'), val))
                    note = (note + ' ' if note else '') + f'Emails disagree about the {fld}; to confirm.'
                else:
                    note = (note + ' ' if note else '') + f'A later email may have changed the {fld}; not confirmed.'
                log['unsure_moves'].append((title, fld, old_rec.get('value'), val))
                continue
            conflicts.pop(fld, None)
            log['moves'].append((title, fld, old_rec.get('value'), val))
            moves.append({'field': fld, 'from': old_rec.get('value'), 'to': val, 'on': today,
                          'q': rec['quote'][:160]})
        facts[fld] = rec
    deadline_type = (old or {}).get('deadline_type')
    if facts.get('deadline') and (not old_facts.get('deadline')
                                  or facts['deadline'] is not old_facts.get('deadline')):
        derived = derive_deadline_type(facts['deadline']['quote'])
        said = (dl or {}).get('type') or deadline_type
        deadline_type = derived or said
        if derived and said and derived != said:
            log['corrected'].append((title, 'deadline type', said, derived))
    scrub_note_in = note
    title, t_kinds = scrub_title(title, facts, deadline_type)
    if t_kinds:
        log['wording_stripped'].append((title, 'title', sorted(set(t_kinds))))
    if scrub_note_in:
        note, n_kinds = scrub_note(scrub_note_in, facts, deadline_type)
        if n_kinds:
            log['wording_stripped'].append((title, 'note', sorted(set(n_kinds))))
        note = note or None
    hints = [title] + [f['quote'] for f in facts.values() if f]
    kid_said = a.get('kid') if a.get('kid') is not None else (old or {}).get('kid')
    if old is not None and (kid_said or '') == (old.get('kid') or ''):
        kid = old.get('kid') or ''          # unchanged kid keeps its earlier check
    else:
        kid, why = check_kid(kid_said, evs.get('kid'), corpus, mmap, ctx, hints)
        if why and (kid_said or '').strip():
            log['kid_blanked'].append((title, kid_said, why))
            if old:
                kid = old.get('kid') or ''
    if iid is None:
        iid = f"it{store.setdefault('next_id', 1):04d}"
        store['next_id'] += 1
        while iid in store.get('items', {}):          # never reuse an id
            iid = f"it{store['next_id']:04d}"
            store['next_id'] += 1
    srcs_before = set((old or {}).get('sources', []))
    rec = {'id': iid, 'kind': a.get('kind') or (old or {}).get('kind') or 'event', 'title': title,
           'kid': kid, 'status': 'open', 'certainty': certainty, 'facts': facts,
           'deadline_type': deadline_type, 'event_of': a.get('event_of') or (old or {}).get('event_of'),
           'note': note, 'sources': list(srcs_before), 'source_roles': dict((old or {}).get('source_roles') or {}),
           'first_seen': (old or {}).get('first_seen', today), 'updated': today, 'moves': moves,
           'flags': (dict(flags, conflicts=conflicts) if conflicts
                     else {k: v for k, v in flags.items() if k != 'conflicts'}),
           'history': list((old or {}).get('history') or []) + [{'on': today, 'action': 'update' if old else 'new'}]}
    if old and old['status'] == 'hidden' and any(m['on'] == today for m in moves):
        rec['resurfaced'] = True
        rec['closed_by'] = None
        log['resurfaced'].append(title)
    elif old and old['status'] == 'hidden':
        rec['status'] = 'hidden'              # a parent's Hide wins
        rec['closed_by'] = old.get('closed_by')
        rec['closed_on'] = old.get('closed_on')
    if old and old['status'] == 'expired' and item_over(rec, date.fromisoformat(today), store.get('items')):
        rec['status'] = 'expired'
        rec['closed_on'] = old.get('closed_on')
    for fld, f in facts.items():
        if f and f.get('msg_id') and f['msg_id'] not in srcs_before:
            _add_source(rec, f['msg_id'], 'origin' if not srcs_before and not rec['sources'] else 'update')
    for ev in evs.values():
        mid = mmap.get((ev or {}).get('m')) if isinstance(ev, dict) else None
        if mid and not corpus.get(mid, {}).get('ours'):
            _add_source(rec, mid, 'update' if srcs_before else 'origin')
    return rec


def _record_decisions(store, answer, mmap, imap, nlabel, seen_refs, corpus, ctx, today, log,
                      trusted_refs=None):
    decisions = store.setdefault('decisions', {})
    for d in answer.get('messages') or []:
        mid = mmap.get(d.get('m'))
        m = corpus.get(mid)
        if not mid or not m:
            continue
        kind = d.get('decision')
        if kind == 'items':
            labels = list(d.get('items') or [])
            if trusted_refs is not None and any(x not in trusted_refs for x in labels):
                continue                      # its items may have been cut off with the answer
            ids = [nlabel.get(x) or imap.get(x) for x in labels]
            ids = [i for i in ids if i]
            if not ids and not any(x in seen_refs for x in labels):
                continue                      # claims it touched items, names none the reader returned
            decisions[mid] = {'d': 'items', 'items': ids, 'on': today}
            for iid in ids:
                it = store['items'].get(iid)
                if it is not None:
                    _add_mention(it, mid)
        elif kind == 'no_kid_content':
            reason = str(d.get('reason') or '').strip()
            if _kid_mention(m, ctx) and len(reason) < MIN_SKIP_REASON:
                log['weak_skips'].append((m.get('subject'), 'names a kid/school but no reason to skip'))
                continue
            decisions[mid] = {'d': 'no_kid_content', 'reason': reason[:200], 'on': today}
        else:
            continue
        log['decided'].append(mid)
    prune_decisions(store)


def prune_decisions(store, keep=DECISIONS_KEEP):
    """Keep the newest `keep` per-message decisions (by the day they were
    made); the rest are only history. Returns how many were dropped."""
    decisions = store.get('decisions') or {}
    if len(decisions) <= keep:
        return 0
    ranked = sorted(decisions, key=lambda k: ((decisions[k] or {}).get('on') or '', k))
    drop = ranked[:len(decisions) - keep]
    for k in drop:
        decisions.pop(k, None)
    return len(drop)


# ---------------------------------------------------------------------------
# The cursor: only moves past messages the reader gave a decision on
# ---------------------------------------------------------------------------

def advance_cursor(store, corpus, new_ids, decided, count_failures=True):
    """Walk the new mail oldest to newest and move the cursor past every
    message that got a decision. The first undecided message stops the walk
    (it counts a failure); one that has failed MAX_MSG_FAILS times is
    flagged and passed, never retried forever. `count_failures=False` is for
    an answer that was cut off: the walk still stops at the first undecided
    message, but nobody is blamed for it. Returns
    {'cursor', 'passed', 'stopped_at', 'flagged'}."""
    fails = store.setdefault('fails', {})
    decided = set(decided)
    cursor = store.get('cursor')
    flagged, passed, stopped = [], 0, None
    for mid in sorted((i for i in new_ids if i in corpus), key=lambda i: (corpus[i]['when'], i)):
        if mid in decided:
            cursor = _utc(corpus[mid]['when'])
            fails.pop(mid, None)
            passed += 1
            continue
        if not count_failures:
            stopped = mid
            break
        fails[mid] = fails.get(mid, 0) + 1
        if fails[mid] >= MAX_MSG_FAILS:
            flagged.append(mid)
            cursor = _utc(corpus[mid]['when'])
            store.setdefault('flagged_msgs', {})[mid] = {
                'subject': corpus[mid].get('subject'), 'from': corpus[mid].get('from'),
                'fails': fails[mid]}
            fails.pop(mid, None)
            passed += 1
            continue
        stopped = mid
        break
    store['cursor'] = cursor
    return {'cursor': cursor, 'passed': passed, 'stopped_at': stopped, 'flagged': flagged}


# ---------------------------------------------------------------------------
# The parent's own Done / Hide always wins
# ---------------------------------------------------------------------------

class ParentActions(list):
    """The parent's recent Done / Hide records, plus whether the read was
    COMPLETE (every source answered and none hit its row limit). Only a
    complete list can say an action is gone."""
    complete = False


def read_parent_actions(db, user_id, today_iso, days=sl.PARENT_ACTION_DAYS, limit=sl.PARENT_ACTION_LINES):
    """Like `simple_letter.parent_actions`, but it says whether it could read
    everything: a database error, or a list cut at its limit, leaves
    `complete` False, so a missing action is never mistaken for an undo."""
    out = ParentActions()
    today = _day(today_iso) or date.today()
    cutoff = (today - timedelta(days=days)).isoformat()
    complete = True
    try:
        rows = db.get_dismissed_items_detailed(user_id, days=days, limit=limit) or []
        complete = complete and len(rows) < limit
        for r in rows:
            out.append({'what': 'hid', 'title': str(r.get('title') or ''), 'kid': str(r.get('kid') or ''),
                        'date': str(r.get('item_date') or ''), 'when': str(r.get('dismissed_at') or '')[:10]})
    except Exception as e:
        complete = False
        _log(f'dismissed items unreadable (non-fatal): {type(e).__name__}')
    try:
        rows = db.get_done_actions(user_id, limit=limit) or []
        complete = complete and len(rows) < limit
        for r in rows:
            when = str(r.get('done_at') or '')[:10]
            if when and when < cutoff:
                continue
            out.append({'what': 'done', 'title': str(r.get('task') or ''), 'kid': str(r.get('child_name') or ''),
                        'date': str(r.get('deadline') or '')[:10], 'when': when})
    except Exception as e:
        complete = False
        _log(f'done items unreadable (non-fatal): {type(e).__name__}')
    out[:] = sorted((r for r in out if r['title']), key=lambda r: r['when'], reverse=True)
    out.complete = complete
    return out


def item_occurrence_days(item):
    """The days that identify THIS occurrence of an item in the app: its
    start day (an event), its deadline and the last day it can be done (a
    to-do). The app's own Done / Hide record carries one of them."""
    days = set()
    for fld in ('start', 'deadline'):
        v = fact_value(item, fld)
        if _day(v):
            days.add(_day(v).isoformat())
    due = todo_due_day(item)
    if due:
        days.add(due.isoformat())
    return days


def action_day_fits(action_day, item):
    """Does a parent action's date name this item's occurrence? An action
    with no date, or an item with no day to compare, fits by title alone (it
    always did); an action dated to another day of the same title is that
    OTHER occurrence's. A repeating item has one record for all its days, so
    a day on its weekdays fits it."""
    d = _day(action_day)
    if not d:
        return True
    days = item_occurrence_days(item)
    rep = fact_value(item, 'repeat') or {}
    if rep.get('weekdays'):
        wd = {str(w).lower()[:3] for w in rep['weekdays']}
        if _DOW[d.weekday()].lower() in wd:
            return True
    if not days:
        return True
    return d.isoformat() in days


def _same_action(a, rec):
    """Is this current parent action the one an item recorded when it was
    closed? Same kind of action, same title, kids that do not disagree, and
    the same day when both carry one (hiding Nov 2's practice is not hiding
    Nov 9's)."""
    if a.get('what') != rec.get('what') or norm(a.get('title')) != norm(rec.get('title')):
        return False
    da, dr = _day(a.get('date')), _day(rec.get('date'))
    if da and dr and da != dr:
        return False
    kid_a, kid_i = (a.get('kid') or '').strip(), (rec.get('kid') or '').strip()
    return not (kid_a and kid_i and norm(kid_a) != norm(kid_i) and 'family' not in (norm(kid_a), norm(kid_i)))


def reopen_undone_parent_actions(store, actions, today):
    """The parent undid a Hide or a Done: the record is gone from the app. The
    item she closed that way (and only that one: it carries the action it was
    closed by) opens again. Nothing closes or reopens unless the read was
    complete and the action is recent enough for the list to still show it;
    an item closed by an email, by its own date or by anything else is never
    touched. Returns how many items were reopened."""
    if not getattr(actions, 'complete', False):
        return 0
    floor = (date.fromisoformat(today) - timedelta(days=sl.PARENT_ACTION_DAYS - 2)).isoformat()
    n = 0
    for it in store.get('items', {}).values():
        # A weekly series keeps one exception per day she hid or finished; an
        # undo of one day removes that day's exception and nothing else.
        for iso, rec in list((it.get('skip_records') or {}).items()):
            if not rec.get('when') or rec['when'] < floor:
                continue
            if any(_same_action(a, rec) for a in actions):
                continue
            it['skip_records'].pop(iso, None)
            it['skip_dates'] = sorted(set(it.get('skip_dates') or []) - {iso})
            it.setdefault('history', []).append({'on': today, 'action': 'parent_undo', 'day': iso})
            n += 1
        rec = it.get('parent_action')
        if it.get('status') not in ('done', 'hidden') or it.get('closed_by') != 'parent' or not rec:
            continue
        if not rec.get('when') or rec['when'] < floor:
            continue                      # too old for the list to say either way
        if any(_same_action(a, rec) for a in actions):
            continue
        it['status'] = 'open'
        it['closed_by'] = None
        it['closed_on'] = None
        it.pop('parent_action', None)
        it['parent_undone'] = today
        it.setdefault('history', []).append({'on': today, 'action': 'parent_undo'})
        n += 1
    return n


def mark_parent_decisions(store, actions, today):
    """Items the parent already finished or hid (the app's own Done / Hide
    records, as `simple_letter.parent_actions` reads them) are closed here,
    by the exact same title only, so a letter never tells her to do again
    what she did. Returns how many items were closed."""
    n = 0
    for a in actions or []:
        title = norm(a.get('title'))
        if not title:
            continue
        for it in store.get('items', {}).values():
            if it.get('status') != 'open' or norm(it.get('title')) != title:
                continue
            kid_a, kid_i = (a.get('kid') or '').strip(), (it.get('kid') or '').strip()
            if kid_a and kid_i and norm(kid_a) != norm(kid_i) and 'family' not in (norm(kid_a), norm(kid_i)):
                continue
            if not action_day_fits(a.get('date'), it):
                continue                  # another day's occurrence of the same title
            rep = fact_value(it, 'repeat') or {}
            if rep.get('weekdays'):
                # One day of a weekly series is not the series: the day gets
                # its own exception and every other day stays. An action with
                # no day cannot say which one, so it closes nothing (flagged
                # for review, never silently ending every future week).
                d = _day(a.get('date'))
                if not d:
                    flags = it.setdefault('flags', {})
                    if not flags.get('unsupported_series_action'):
                        flags['unsupported_series_action'] = {
                            'what': a.get('what'), 'on': today,
                            'why': 'a Hide or Done with no day on a weekly series: left open'}
                        n += 1
                    continue
                iso = d.isoformat()
                if iso in (it.get('skip_dates') or []):
                    continue
                it['skip_dates'] = sorted(set(it.get('skip_dates') or []) | {iso})
                it.setdefault('skip_records', {})[iso] = {
                    'what': a.get('what'), 'title': a.get('title'), 'kid': a.get('kid') or '',
                    'date': iso, 'item_id': it.get('id'), 'when': a.get('when') or today}
                it.setdefault('history', []).append({'on': today, 'action': 'parent_' + (
                    'done' if a.get('what') == 'done' else 'hidden') + '_one_day', 'day': iso})
                n += 1
                continue
            it['status'] = 'done' if a.get('what') == 'done' else 'hidden'
            it['closed_on'] = today
            it['closed_by'] = 'parent'
            it['parent_action'] = {'what': a.get('what'), 'title': a.get('title'), 'kid': a.get('kid') or '',
                                   'date': _day(a.get('date')).isoformat() if _day(a.get('date')) else '',
                                   'item_id': it.get('id'), 'when': a.get('when') or today}
            it.setdefault('history', []).append({'on': today, 'action': 'parent_' + it['status']})
            n += 1
    return n


def record_message_meta(store, corpus):
    """Keep subject / sender / sent time of every message an item points at,
    so the letter can name the email behind a row without re-fetching it."""
    meta = store.setdefault('msgs', {})
    for it in store.get('items', {}).values():
        for mid in it.get('sources') or []:
            m = corpus.get(mid)
            if m and mid not in meta:
                meta[mid] = {'subject': m.get('subject', ''), 'from': m.get('from', ''),
                             'when': _utc(m['when'])}


# ---------------------------------------------------------------------------
# Today's layout: verified items -> the parsed shape the one-brain renderer
# consumes (the shape the writer produces), then the renderer, read-only.
# ---------------------------------------------------------------------------

_DOW = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
_NO_LINK_PREFIXES = ('sms-', 'upload-')


def fmt_day(iso):
    d = _day(iso)
    return f"{_DOW[d.weekday()]} {d.strftime('%b')} {d.day}" if d else str(iso or '')


def next_occurrence(item, today):
    """The next day a repeating item happens on or after `today`, or None.
    A day the parent hid or finished on its own (an exception recorded on the
    series, `skip_dates`) is passed over; every other day still happens."""
    rep = fact_value(item, 'repeat') or {}
    days = [str(w).lower()[:3] for w in rep.get('weekdays') or []]
    if not days:
        return None
    start = max(today, _day(rep['from'])) if _day(rep.get('from')) else today
    until = _day(rep.get('until'))
    skips = set(item.get('skip_dates') or [])
    for i in range(0, 8 + 7 * len(skips)):
        d = start + timedelta(days=i)
        if until and d > until:
            break
        if _DOW[d.weekday()].lower() in days and d.isoformat() not in skips:
            return d.isoformat()
    return None


def _source_of(store, item):
    """(gmail id, subject, sender) of the email behind a row: the one that
    states its main fact (a to-do's deadline, an event's day), else the
    newest real email behind the item."""
    meta = store.get('msgs') or {}
    order = ('deadline', 'start', 'time', 'place') if item.get('kind') == 'todo' \
        else ('start', 'time', 'place', 'deadline')
    candidates = [((item.get('facts') or {}).get(f) or {}).get('msg_id') for f in order]
    candidates += list(reversed(item.get('sources') or []))
    for mid in candidates:
        if not mid or str(mid).startswith(_NO_LINK_PREFIXES):
            continue
        m = meta.get(mid) or {}
        return mid, m.get('subject', ''), m.get('from', '')
    return '', '', ''


def _newest_source_day(store, item):
    meta = store.get('msgs') or {}
    days = [(meta.get(mid) or {}).get('when', '')[:10] for mid in item.get('sources') or []]
    return max([d for d in days if d] or [item.get('first_seen', '')])


def clean_note(note, limit=240):
    """The reader's note as the parent sees it: no M-/I-/N-labels, and no
    more than two sentences / `limit` characters."""
    text = re.sub(r"\bM\d+(?:'s)?\b", 'an email', str(note or ''))
    text = re.sub(r'\b[IN]\d+\b', 'another item', text).strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    end = max(cut.rfind('. '), cut.rfind('! '), cut.rfind('? '))
    return (cut[:end + 1] if end >= 40 else cut.rstrip() + '...').strip()


def _conflict(item, fld):
    return ((item.get('flags') or {}).get('conflicts') or {}).get(fld)


def _conflict_text(label, fld, c):
    if fld in ('start', 'end', 'deadline'):
        return f"{label} to confirm: emails say {fmt_day(c.get('old'))} or {fmt_day(c.get('new'))}."
    return f"{label} to confirm: emails say {c.get('old')} or {c.get('new')}."


def printed_title(item):
    """The title as the letter prints it: no date, time, amount or deadline
    phrase the item's verified facts do not state."""
    return scrub_title(item.get('title') or '', item.get('facts'), item.get('deadline_type'))[0]


def printed_note(item):
    return scrub_note(item.get('note') or '', item.get('facts'), item.get('deadline_type'))[0]


def display_rows(store, today):
    """What the letter shows, as plain dicts, from the OPEN items: events
    (with the next occurrence of a repeating one), to-dos, and a canceled
    item for two days. Code decides what is shown; nothing is invented.
    Each row: {item, kind, title, kid, date, end, time, place, deadline,
    description, status, layer, uncertain, late}. A to-do's `deadline` is the
    LAST DAY it can still be done ("before Nov 4" is Nov 3), the date the
    heading and the calendar link carry. A date, time or place two emails
    disagree about is NOT shown as current: the row says it is to confirm
    (`uncertain`). An overdue payment, form or registration stays, marked
    overdue (`late`)."""
    items = store.get('items', {})
    iso_today = today.isoformat()
    rows = []
    for it in items.values():
        st = it.get('status')
        kind = 'todo' if it.get('kind') == 'todo' else 'event'
        title = printed_title(it)
        start = fact_value(it, 'start')
        if st == 'cancelled':
            if (it.get('closed_on') or '') >= (today - timedelta(days=2)).isoformat() \
                    and (not start or start >= iso_today):
                rows.append({'item': it, 'kind': 'event', 'title': title if re.search(r'cancel', title, re.I)
                             else f'{title} (canceled)', 'kid': it.get('kid') or '',
                             'date': start or iso_today, 'end': None, 'time': fact_value(it, 'time') or '',
                             'place': fact_value(it, 'place') or '', 'deadline': None,
                             'description': 'Canceled.', 'status': 'cancelled', 'layer': 'must_know',
                             'uncertain': [], 'late': False})
            continue
        if st != 'open' or item_over(it, today, items):
            continue
        parts, status, uncertain = [], '', []
        planned = it.get('certainty') == 'planned'
        note = clean_note(printed_note(it)) if it.get('note') else ''
        if kind == 'todo':
            dl = fact_value(it, 'deadline')
            cdl = _conflict(it, 'deadline')
            due = todo_due_day(it)
            late = False
            if cdl:
                due = None
                uncertain.append('deadline')
                parts.append(_conflict_text('Deadline', 'deadline', cdl))
            elif dl and it.get('deadline_type') == 'before' and due:
                parts.append(f'Due before {fmt_day(dl)} (so by {fmt_day(due.isoformat())}).')
            if due and due < today:
                late = True
                parts.insert(0, f'Overdue: was due {fmt_day(due.isoformat())}.')
            eo = items.get(it.get('event_of') or '')
            if eo and eo.get('status') == 'open' and fact_value(eo, 'start') and not _conflict(eo, 'start'):
                parts.append(f"{printed_title(eo)}, {fmt_day(fact_value(eo, 'start'))}.")
            if planned and not cdl:
                parts.append('Not confirmed yet.')
            if note:
                parts.append(note)
            days_left = (due - today).days if due else None
            rows.append({'item': it, 'kind': 'todo', 'title': title, 'kid': it.get('kid') or '',
                         'date': None, 'end': None, 'time': '', 'place': '',
                         # A late to-do carries no date heading (the renderer drops a
                         # to-do dated days ago): it is undated, and says Overdue.
                         'deadline': due.isoformat() if due and not late else None,
                         'late_since': due.isoformat() if late else None,
                         'description': ' '.join(parts), 'status': '',
                         'uncertain': uncertain, 'late': late,
                         'old_undated': bool(not dl and not cdl and _newest_source_day(store, it)
                                             < (today - timedelta(days=21)).isoformat()),
                         'layer': 'must_know' if late or (days_left is not None and days_left <= 3) else 'worth_knowing'})
            continue
        end = fact_value(it, 'end')
        rep = fact_value(it, 'repeat') or {}
        date_s = start
        time_s = fact_value(it, 'time') or ''
        place_s = fact_value(it, 'place') or ''
        c_start, c_end = _conflict(it, 'start'), _conflict(it, 'end')
        c_time, c_place = _conflict(it, 'time'), _conflict(it, 'place')
        if c_start:
            date_s = ''
            end = None
            uncertain.append('start')
            parts.append(_conflict_text('Date', 'start', c_start))
        elif rep.get('weekdays'):
            date_s = next_occurrence(it, today)
            if not date_s:
                continue
            parts.append('Every ' + '/'.join(rep['weekdays'])
                         + (f" through {fmt_day(rep['until'])}." if rep.get('until') else '.'))
        elif not date_s:
            parts.append('Date not announced.')
        elif date_s < iso_today and end and end >= iso_today:
            parts.append(f'Started {fmt_day(date_s)}; through {fmt_day(end)}.')
            date_s = iso_today
        if c_end and not c_start:
            end = None
            uncertain.append('end')
            parts.append(_conflict_text('End date', 'end', c_end))
        if c_time:
            time_s = ''
            uncertain.append('time')
            parts.append(_conflict_text('Time', 'time', c_time))
        if c_place:
            place_s = ''
            uncertain.append('place')
            parts.append(_conflict_text('Place', 'place', c_place))
        if date_s and _day(date_s) and (_day(date_s) - today).days > 120:
            continue
        recent = [mv for mv in it.get('moves') or []
                  if mv.get('field') == 'start' and (mv.get('on') or '') >= (today - timedelta(days=7)).isoformat()]
        if recent and recent[-1].get('from') and recent[-1].get('to') and not c_start:
            parts.insert(0, f"Moved: now {fmt_day(recent[-1]['to'])} (was {fmt_day(recent[-1]['from'])}).")
            status = 'moved'
        if planned and not uncertain:
            parts.append('Planned, not confirmed yet.')
        if note:
            parts.append(note)
        near = _day(date_s) and (_day(date_s) - today).days <= 1
        rows.append({'item': it, 'kind': 'event', 'title': title, 'kid': it.get('kid') or '',
                     'date': date_s or '', 'end': end if end and end != date_s else None,
                     'time': time_s, 'place': place_s,
                     'deadline': None, 'description': ' '.join(parts), 'status': status,
                     'uncertain': uncertain, 'late': False,
                     'layer': 'must_know' if (near or status) else 'worth_knowing'})
    return rows


def rows_to_writer_data(rows, store):
    """display rows -> the JSON the writer would have produced (events and
    action_items), item ids kept in a parallel list."""
    events, actions, order = [], [], []
    for r in rows:
        gid, subj, _sender = _source_of(store, r['item'])
        common = {'child': r['kid'], 'description': r['description'], 'source_subject': subj,
                  'gmail_id': gid, 'layer': r['layer']}
        if r['kind'] == 'todo':
            actions.append(dict(common, task=r['title'], deadline=r['deadline'] or '',
                                urgency='high' if r['layer'] == 'must_know' else 'medium'))
            order.append(('action', r['item']['id']))
        else:
            row = dict(common, title=r['title'], date=r['date'] or '', time=r['time'],
                       location=r['place'])
            if r.get('end'):
                row['end_time'] = r['end']
            events.append(row)
            order.append(('event', r['item']['id']))
    return {'events': events, 'action_items': actions}, order


def items_to_parsed(store, today, ctx, email_count=0):
    """The parsed dict the existing one-brain renderer consumes, built only
    from verified, open items. Returns (parsed, rows_meta) where rows_meta
    is [(kind, item id, title)] in render order."""
    import oneshot_digest as od
    rows = display_rows(store, today)
    data, _order = rows_to_writer_data(rows, store)
    parsed = od._normalize_parsed(data, ctx.children, one_brain=True)
    by_kind = {'event': [r for r in rows if r['kind'] != 'todo'],
               'action': [r for r in rows if r['kind'] == 'todo']}
    meta = []
    for key, kind in (('events', 'event'), ('action_items', 'action')):
        for row, src in zip(parsed.get(key) or [], by_kind[kind]):
            gid, subj, sender = _source_of(store, src['item'])
            if gid:
                row['gmail_id'] = gid
                row['source_email_id'] = gid
                row['source_subject'] = subj
                row['source_sender'] = sender
            if src.get('status'):
                row['status'] = src['status']
            meta.append((kind, src['item']['id'], src['title']))
    parsed['_email_count'] = email_count
    parsed['_verified_reader'] = True
    return parsed, meta


def render_letter(db, user_id, parsed, now_local):
    """The letter, printed by today's renderer in a read-only, no-model,
    no-persist, no-send render (strict shadow). Returns
    (html, text, subject, write_attempts)."""
    import oneshot_digest as od
    try:
        from digest_policy_gate import _ReadOnlyDb
    except Exception as e:
        # Never fall back to the real database: a render that cannot be
        # fenced does not run.
        raise RuntimeError('the read-only database guard is unavailable; '
                           'refusing to render against the live database') from e
    guarded = _ReadOnlyDb(db)
    html, text, subject = od.render_oneshot_html(
        guarded, user_id, parsed, now=now_local, strict_shadow=True)
    return html, text, subject, list(getattr(guarded, 'attempts', []) or [])


def _visible_text(html):
    import html as _html
    return re.sub(r'\s+', ' ', _html.unescape(re.sub(r'<[^>]+>', ' ', html or '')))


_ROW_START = '<table class="dn-row"'
_ROW_END_MARKS = ('<!--dn-eyebrow-->', '<div class="dn-section-heading"', '<div style="border-top:1px solid')
_DIV_RE = r'<div class="{cls}">(.*?)</div>'


def _strip_tags(fragment):
    import html as _html
    return re.sub(r'\s+', ' ', _html.unescape(re.sub(r'<[^>]+>', ' ', fragment or ''))).strip()


def _ymd(compact):
    """'20261104' -> date(2026, 11, 4); None when it is not a real day."""
    try:
        return date(int(compact[:4]), int(compact[4:6]), int(compact[6:8]))
    except (TypeError, ValueError):
        return None


def rendered_rows(html):
    """The letter's printed rows, read back out of the final HTML only (never
    the plain-text twin): [{title, date_label, md, cal, text}]. `md` is the
    (month, day) the date heading shows; `cal` the start day of the
    "+Calendar" link, when the row has one."""
    html = html or ''
    out = []
    parts = html.split(_ROW_START)[1:]
    for seg in parts:
        cut = min([i for i in (seg.find(mk) for mk in _ROW_END_MARKS) if i >= 0] or [len(seg)])
        seg = seg[:cut]
        t = re.search(_DIV_RE.format(cls='dn-row-title'), seg, re.S)
        title_html = re.sub(r'<span class="dn-row-time">.*?</span>', '', t.group(1), flags=re.S) if t else ''
        d = re.search(_DIV_RE.format(cls='dn-row-date'), seg, re.S)
        label = _strip_tags(d.group(1)) if d else ''
        md = None
        mm = re.search(r'\b(' + _MONTHS_RE + r')\.?\s+(\d{1,2})\b', label, re.I)
        if mm:
            md = (_MONTH_NUM.get(mm.group(1)[:3].lower()), int(mm.group(2)))
        cal = cal_full = cal_end = cal_start_t = cal_end_t = None
        cm = re.search(CAL_DATES_RE, seg.replace('&amp;', '&'))
        if cm:
            cal = (int(cm.group(1)[4:6]), int(cm.group(1)[6:8]))
            cal_full = _ymd(cm.group(1))
            cal_start_t = cm.group(2) or None
            cal_end = _ymd(cm.group(3)) if cm.group(3) else None
            cal_end_t = cm.group(4) or None
        out.append({'title': _strip_tags(title_html), 'date_label': label, 'md': md, 'cal': cal,
                    'cal_full': cal_full, 'cal_end': cal_end, 'cal_start_t': cal_start_t,
                    'cal_end_t': cal_end_t, 'text': _strip_tags(seg)})
    return out


# The "+ Calendar" link's whole interval: start day, optional start clock,
# end day, optional end clock (YYYYMMDD[THHMM[SS]]/YYYYMMDD[THHMM[SS]]).
CAL_DATES_RE = (r'calendar\.google\.com[^"\']*?[?&;]dates=(\d{8})(?:T(\d{4,6}))?'
                r'(?:(?:/|%2F)(\d{8})(?:T(\d{4,6}))?)?')


def _hhmm_minutes(t):
    """'180000' / '1800' -> minutes since midnight; None when it is not a clock."""
    t = str(t or '')
    if len(t) < 4 or not t[:4].isdigit():
        return None
    h, mi = int(t[:2]), int(t[2:4])
    return h * 60 + mi if h < 24 and mi < 60 else None


def expected_calendar_interval(kind, want_d, want_end, want_time):
    """The "+ Calendar" interval the shared renderer owes an item, computed
    from the item's own stored facts with calendar_dates.calendar_interval,
    the one rule every outbound calendar path uses. Returns
    (all_day, first_day, exclusive_end_day) for an all-day span, or
    (False, start_datetime, end_datetime) for a timed one. A to-do, an
    event with no clock and a camp whose start has a clock but whose end is
    only a DATE on a later day are all-day spans through the day after the
    last day; a timed single-day item is its clock plus the renderer's one
    default hour."""
    from calendar_dates import calendar_interval
    want_min = None
    if kind != 'todo' and want_time:
        mins = sl._clock_minutes(str(want_time))
        want_min = min(mins) if mins else None
    end_s = want_end.isoformat() if (kind != 'todo' and want_end) else ''
    if want_min is None:
        iv = calendar_interval(want_d.isoformat(), end_s, True)
    else:
        start_s = f'{want_d.isoformat()} {want_min // 60:02d}:{want_min % 60:02d}'
        iv = calendar_interval(start_s, end_s, False)
    if iv.all_day:
        return True, date.fromisoformat(iv.start), date.fromisoformat(iv.end)
    start_dt = datetime.combine(want_d, datetime.min.time()) + timedelta(minutes=want_min)
    return False, start_dt, start_dt + timedelta(hours=1)


def calendar_interval_problem(pr, kind, want_d, want_end, want_time):
    """The whole "+ Calendar" interval must equal the item's expected
    interval exactly (`expected_calendar_interval`), and nothing else.
    Returns a short description of what the link carries when it is not,
    else None. Google's all-day end is EXCLUSIVE: Nov 2 alone is
    20261102/20261103 and a Nov 2-6 range, with or without a start clock, is
    20261102/20261107. A one-hour link on the first day of a multi-day camp,
    an all-day item replaced by a timed link, a shorter or longer end and a
    link with no end are all wrong."""
    cs, ce = pr.get('cal_full'), pr.get('cal_end')
    if cs is None:
        return None
    if ce is None:
        return f'calendar link starts {cs.isoformat()} and has no end day'
    all_day, want_s, want_e = expected_calendar_interval(kind, want_d, want_end, want_time)
    st, et = pr.get('cal_start_t'), pr.get('cal_end_t')
    if all_day:
        if st is not None or et is not None:
            return (f'calendar link is timed ({cs.isoformat()} {str(st)[:4]}), '
                    f'not the all-day {want_s.isoformat()} to {want_e.isoformat()}')
        if cs != want_s or ce != want_e:
            return f"calendar link runs {cs.isoformat()} to {ce.isoformat()}, not {want_s.isoformat()} to {want_e.isoformat()}"
        return None
    s_min = _hhmm_minutes(st) if st is not None else None
    e_min = _hhmm_minutes(et) if et is not None else None
    if s_min is None or e_min is None:
        return f'calendar link runs {cs.isoformat()} to {ce.isoformat()} as an all-day span, not the timed {want_s:%Y-%m-%d %H:%M}'
    got_s = datetime.combine(cs, datetime.min.time()) + timedelta(minutes=s_min)
    got_e = datetime.combine(ce, datetime.min.time()) + timedelta(minutes=e_min)
    if got_s != want_s or got_e != want_e:
        return f'calendar link runs {got_s:%Y-%m-%d %H:%M} to {got_e:%Y-%m-%d %H:%M}, not {want_s:%Y-%m-%d %H:%M} to {want_e:%H:%M}'
    return None


def _title_match_score(want, got):
    words = [w for w in re.findall(r'[a-z0-9]{3,}', norm(want))]
    if not words:
        return 1.0
    have = norm(got)
    return sum(1 for w in words if w in have) / len(words)


def conservation(meta, rows, html, text, today, todo_cap=5, store=None):
    """Did the letter print what the store says is due, with the RIGHT facts?
    Each due item must appear as a row of the final HTML (the plain-text twin
    does not count) whose date heading and calendar link show the date the
    store holds (for a to-do, its last action day), whose clock time shows,
    and an item whose date is uncertain or unannounced must not show one.
    Counted apart: `missing` (no row), `wrong_date`, `wrong_time`,
    `uncertain` (printed as "to confirm"), `deferred` (to-do cap, beyond the
    horizon: listed, never silent), `ungraded` (no source evidence behind its
    date, or no HTML at all). Only a run with none missing, none wrong and
    none ungraded is `ok`; `status` is pass, fail or ungraded."""
    today_rows = {r['item']['id']: r for r in rows}
    n_todos = sum(1 for r in rows if r['kind'] == 'todo')
    res = {'rows': len(meta), 'printed': 0, 'deferred': [], 'missing': [], 'wrong_date': [],
           'wrong_time': [], 'uncertain': 0, 'ungraded': 0, 'late': 0, 'unaccounted': [],
           'ok': False, 'status': 'ungraded'}
    if not html or not str(html).strip():
        res['ungraded'] = len(meta)
        res['reason'] = 'no letter HTML to check'
        return res
    printed_rows = rendered_rows(html)
    used = set()
    for kind, iid, title in meta:
        r = today_rows.get(iid) or {}
        want = r.get('date') if r.get('kind') != 'todo' else r.get('deadline')
        want_d = _day(want) if want else None
        want_md = (want_d.month, want_d.day) if want_d else None
        cands = []
        for idx, pr in enumerate(printed_rows):
            if idx in used:
                continue
            score = _title_match_score(title, pr['title'])
            if score >= 0.6:
                cands.append((idx, score, want_md is not None and pr['md'] == want_md))
        if not cands:
            if kind == 'action' and n_todos > todo_cap:
                res['deferred'].append((title, 'to-do cap'))
            elif r.get('date') and _day(r['date']) and (_day(r['date']) - today).days > HORIZON_DAYS:
                res['deferred'].append((title, 'beyond the horizon'))
            else:
                res['missing'].append(title)
            continue
        cands.sort(key=lambda c: (not c[2], -c[1], c[0]))
        idx, _score, date_ok = cands[0]
        used.add(idx)
        pr = printed_rows[idx]
        facts = (r.get('item') or {}).get('facts') or {}
        if want_md is not None and any(not (facts.get(f) or {}).get('quote') or not (facts.get(f) or {}).get('msg_id')
                                       for f in (('deadline',) if r.get('kind') == 'todo' else ('start',))
                                       if facts.get(f)):
            res['ungraded'] += 1
            continue
        bad = False
        if want_md is not None:
            if pr['md'] != want_md or (pr['cal'] is not None and pr['cal'] != want_md):
                shown = pr['md'] or pr['cal']
                res['wrong_date'].append((title, want, f'{shown[0]}/{shown[1]}' if shown else 'no date'))
                bad = True
            elif pr.get('cal_full') is not None and pr['cal_full'] != want_d:
                # same month and day, wrong YEAR: the link would put it on the wrong calendar day
                cf = pr['cal_full']
                res['wrong_date'].append((title, want, f'calendar link {cf.isoformat()}'))
                bad = True
            elif pr.get('cal_full') is not None:
                want_end = _day(r.get('end')) if r.get('kind') != 'todo' and r.get('end') else None
                problem = calendar_interval_problem(pr, r.get('kind'), want_d, want_end, r.get('time'))
                if problem:
                    res['wrong_date'].append((title, want, problem))
                    bad = True
        elif pr['md'] is not None:
            res['wrong_date'].append((title, 'no date', f'{pr["md"][0]}/{pr["md"][1]}'))
            bad = True
        exp_time = r.get('time') if r.get('kind') != 'todo' else ''
        if exp_time and not bad:
            want_min = set(sl._clock_minutes(str(exp_time)))
            if want_min and not (want_min & set(sl._clock_minutes(pr['text']))):
                res['wrong_time'].append((title, exp_time))
                bad = True
        if bad:
            continue
        res['printed'] += 1
        if r.get('uncertain'):
            res['uncertain'] += 1
        if r.get('late'):
            res['late'] += 1
    if store is not None:
        ids = {iid for _k, iid, _t in meta}
        for it in (store.get('items') or {}).values():
            if it.get('status') != 'open' or it.get('id') in ids:
                continue
            if item_over(it, today, store.get('items')):
                continue
            d = _day(fact_value(it, 'start')) if it.get('kind') != 'todo' else None
            if d and (d - today).days > 120:
                res['deferred'].append((it.get('title'), 'beyond the horizon'))
                continue
            rep = fact_value(it, 'repeat') or {}
            if rep.get('weekdays') and not next_occurrence(it, today):
                continue
            res['missing'].append(f"{it.get('title')} (open in the store, not in the letter)")
    res['unaccounted'] = list(res['missing']) + [w[0] for w in res['wrong_date']] + \
        [w[0] for w in res['wrong_time']]
    res['ok'] = not res['missing'] and not res['wrong_date'] and not res['wrong_time'] \
        and not res['ungraded']
    res['status'] = 'pass' if res['ok'] else ('ungraded' if res['ungraded'] and not (
        res['missing'] or res['wrong_date'] or res['wrong_time']) else 'fail')
    return res


# ---------------------------------------------------------------------------
# The reader: one Claude call, Anthropic direct, streaming
# ---------------------------------------------------------------------------

# Proposal v2 list prices, $ per million tokens (input, output). Only used
# when llm_pricing has no price on file for the model; always labelled an
# estimate, never billed truth.
PROPOSAL_PRICES = {'claude-opus-5-5': (4.0, 20.0)}


def make_client():
    """The Anthropic client, direct (never remapped to Grok or ChatGPT)."""
    import anthropic
    key = (os.environ.get('ANTHROPIC_API_KEY') or '').strip()
    if not key:
        raise RuntimeError('the verified reader needs ANTHROPIC_API_KEY')
    return anthropic.Anthropic(api_key=key, timeout=1200.0, max_retries=0)


def usage_summary(usage, model):
    """Tokens and a list-price estimate for one call. The estimate is None
    ('unknown') when there is no price on file -- never $0."""
    import claude_usage
    import llm_pricing
    u = claude_usage.usage_fields(usage)
    cost = llm_pricing.estimate_usd(
        model, u['input_tokens'], u['output_tokens'], u.get('cache_read_tokens', 0),
        u.get('cache_write_tokens', 0))
    basis = 'llm_pricing list price'
    if cost is None and model in PROPOSAL_PRICES:
        pin, pout = PROPOSAL_PRICES[model]
        cost = (u['input_tokens'] * pin + u['output_tokens'] * pout) / 1_000_000.0
        basis = 'proposal v2 list price'
    return {'input_tokens': u['input_tokens'], 'output_tokens': u['output_tokens'],
            'cache_read_tokens': u.get('cache_read_tokens', 0),
            'estimated_usd': round(cost, 4) if cost is not None else None,
            'estimate_basis': basis if cost is not None else 'no price on file'}


def call_reader(prompt, *, model=None, user_id=None, client=None):
    """One streamed Anthropic call. Records usage through the app's
    existing spend log (`caller='verified_reader'`); a call that raises is
    recorded as a failure with unknown cost. Returns {text, stop_reason,
    usage, seconds}."""
    import claude_usage
    import llm_client
    import oneshot_digest as od
    model = model or reader_model()
    if not str(model).lower().startswith('claude'):
        raise ValueError('the verified reader talks to Anthropic directly: pick a claude model')
    client = client or make_client()
    kwargs = od._oneshot_create_kwargs(model, prompt, max_tokens=MAX_TOKENS)
    started = time.time()
    try:
        claude_usage.begin_call()
    except Exception:
        pass
    try:
        with client.messages.stream(**kwargs) as stream:
            resp = stream.get_final_message()
    except Exception as e:
        try:
            claude_usage.log_failure(e, caller='verified_reader.call_failed', model=model,
                                     user_id=user_id)
        except Exception:
            pass
        raise
    od._log_oneshot_call(resp, 'verified_reader', model, user_id)
    return {'text': llm_client.response_text(resp),
            'stop_reason': getattr(resp, 'stop_reason', None),
            'usage': usage_summary(getattr(resp, 'usage', None), model),
            'seconds': round(time.time() - started, 1)}


def parse_answer(text):
    """The reader's JSON object. Raises when there is none."""
    import oneshot_digest as od
    data = od._extract_json(text)
    if not isinstance(data, dict):
        raise ValueError('the reader answered with something that is not a JSON object')
    return data


# ---------------------------------------------------------------------------
# The inbox copy: gather, fetch originals, plan the cold read
# ---------------------------------------------------------------------------

GATHER_ATTEMPTS = 16            # id-only listings one gather may make while it narrows a window


def _gmail_without_vision(user_id):
    """A Gmail client for the gather that never calls a vision model: the
    one model call of a tick is the reader's. PDF text, calendar invites and
    Word/Excel text still come through; a picture is left unread."""
    import oneshot_digest as od
    from auth import get_user_credentials
    from gmail_client import GmailClient
    creds = get_user_credentials(user_id)
    if not creds:
        raise ValueError(f'Could not load OAuth credentials for user {user_id}. Please re-authenticate.')
    gmail = GmailClient(credentials=creds)
    od._bind_mailbox_user(gmail, user_id)
    gmail._no_vision_ocr = True
    return gmail


def _naive_local(dt):
    """`_fetch_window_emails` takes its clock as a naive local datetime."""
    return datetime.fromtimestamp(dt.timestamp())


GATHER_HEADROOM = 20            # slices are sized this far under the cap (mail arrives meanwhile)
FETCH_FAIL_DAYS = 3             # days a message may fail its detail fetch before it is flagged and passed


def _gather_limit():
    """The most mail a slice may list: the cap less some headroom."""
    return max(1, GATHER_CAP - min(GATHER_HEADROOM, GATHER_CAP // 5))


def _list_window(gmail, lo, hi, now_utc, skip, limit):
    """Message ids and thread ids Gmail lists in [lo, hi], from `messages.list`
    alone: no detail, attachment or vision call. Stops paging once more than
    `limit` messages outside `skip` have been seen."""
    from gmail_client import _execute_read
    after_ts = int(lo.timestamp())
    try:
        from oneshot_shared_utils import _build_scan_query
        query = _build_scan_query(after_ts)
    except Exception:
        query = f'after:{after_ts} -category:social'
    if hi < now_utc:
        query += f' before:{int(hi.timestamp())}'
    rows, fresh, token = [], 0, None
    while True:
        resp = _execute_read(gmail.service.users().messages().list(
            userId='me', q=query, maxResults=200, pageToken=token))
        for m in (resp.get('messages') or []):
            mid = str(m.get('id') or '')
            if not mid:
                continue
            rows.append({'id': mid, 'threadId': str(m.get('threadId') or mid)})
            if mid not in skip:
                fresh += 1
        token = resp.get('nextPageToken')
        if fresh > limit or not token:
            return rows


def _count_window_ids(gmail, lo, hi, now_utc, skip, limit):
    """How many listed messages (not in `skip`) fall in [lo, hi]."""
    return sum(1 for r in _list_window(gmail, lo, hi, now_utc, skip, limit) if r['id'] not in skip)


def _message_time(gmail, mid):
    """The time Gmail gives a message (no body), or None."""
    try:
        from gmail_client import _execute_read
        got = _execute_read(gmail.service.users().messages().get(userId='me', id=mid, format='minimal'))
        return datetime.fromtimestamp(int(got['internalDate']) / 1000.0, tz=timezone.utc)
    except Exception:
        return None


def _default_gather_new(ctx, store, now_utc, children=None):
    """New mail since the cursor. Gmail lists newest first and a read keeps
    only GATHER_CAP messages, so a window with more than that would lose its
    OLDEST mail. The window is therefore sized from message ids alone (cheap
    listings, no detail fetch) and narrowed from the cursor forward: the older
    half first, an empty older slice stepped over exactly (the next slice
    starts where it ended), until a slice fits with some headroom. Only that
    slice is then fetched in full, and messages the reader already has a
    decision for are not fetched at all (their ids are kept so a decided
    thread-mate can still be shown as context). A listed message whose detail
    could not be fetched is reported in `ctx.fetch_failed` so the caller holds
    the cursor in front of it. `ctx.gather_end` says how far this read
    reaches: the caller treats nothing after it as new and moves the cursor no
    further."""
    import oneshot_digest as od
    ctx.gather_end, ctx.gather_unresolved = None, False
    ctx.fetch_failed, ctx.decided_context = {}, {}
    cursor = store.get('cursor')
    days = 2
    if cursor:
        c = datetime.fromisoformat(cursor)
        if c.tzinfo is None:
            c = c.replace(tzinfo=timezone.utc)
        days = min(COLD_DAYS, max(2, math.ceil((now_utc - c).total_seconds() / 86400.0) + 1))
    gmail = _gmail_without_vision(ctx.user_id)
    skip = {str(k) for k in (store.get('decisions') or {})}
    lo, hi = now_utc - timedelta(days=days), now_utc
    limit = _gather_limit()
    fits = False
    for _attempt in range(GATHER_ATTEMPTS):
        n = _count_window_ids(gmail, lo, hi, now_utc, skip, limit)
        if n > limit:
            hi = lo + (hi - lo) / 2                    # too much: the older half first
        elif n == 0 and hi < now_utc:
            lo, hi = hi, now_utc                       # nothing there: start where it ended
        else:
            fits = True
            break
    ctx.gather_unresolved = not fits
    if not fits:
        return []
    # hi is frozen now: the fetch is told the same instant the listing used.
    excluded = set()

    def exclude(email):
        gone = od._is_roundup_email(email, ctx.email)
        if gone:
            excluded.add(str(email.get('gmail_id') or ''))
        return gone
    kwargs = dict(cap=GATHER_CAP, gmail_client=gmail, exclude_email=exclude, now=_naive_local(hi))
    if skip:
        kwargs['skip_ids'] = skip
    if hi < now_utc:
        kwargs['before_days'] = 0
        ctx.gather_end = hi
    emails = od._fetch_window_emails(ctx.user_id, (hi - lo).total_seconds() / 86400.0, **kwargs)
    # Who was listed but neither returned nor deliberately left out? A detail
    # fetch that quietly failed must hold the cursor, not drop the message.
    try:
        rows = _list_window(gmail, lo, hi, now_utc, skip, limit + GATHER_HEADROOM)
        got = {str(e.get('gmail_id') or '') for e in emails}
        for r in rows:
            if r['id'] in skip:
                ctx.decided_context.setdefault(r['threadId'], []).append(r['id'])
            elif r['id'] not in got and r['id'] not in excluded:
                ctx.fetch_failed[r['id']] = _message_time(gmail, r['id'])
    except Exception as e:
        _log(f'could not re-list the window to check the fetch (non-fatal): {type(e).__name__}')
    return _augment(emails, ctx)


def _default_gather_cold(ctx, today_iso):
    import oneshot_digest as od
    emails = od.gather_lookback_emails(
        ctx.user_id, as_of=today_iso, days=COLD_DAYS, extra_query=od.ENROLLMENT_GMAIL_QUERY,
        matcher=od._is_enrollment_mail, label='verified-cold',
        gmail_client=_gmail_without_vision(ctx.user_id))
    return _augment(emails, ctx)


def _augment(emails, ctx):
    try:
        import oneshot_digest as od
        return od._augment_gathered_emails(emails, children=ctx.children, one_brain=True,
                                           invite_cards=False)
    except Exception as e:
        _log(f'augment skipped (non-fatal): {type(e).__name__}')
        return emails


def usable_messages(emails, ctx):
    """Gathered emails -> message records. Our own letters and mail with no
    readable sent time are left out (and counted)."""
    msgs, skipped = {}, {'ours': 0, 'undated': 0}
    for em in emails or []:
        if _is_ours(em):
            skipped['ours'] += 1
            continue
        m = make_msg(em, ctx.tz)
        if m is None:
            skipped['undated'] += 1
            continue
        if m['id'] not in msgs:
            msgs[m['id']] = m
    return msgs, skipped


def _default_fetch_original(user_id):
    """fetch(gmail_id) -> an email dict read through the same Gmail path the
    gather uses, but with the no-vision client: fetching an original never
    triggers a picture read."""
    import oneshot_digest
    holder = {}

    def fetch(gmail_id):
        gmail = holder.get('client')
        if gmail is None:
            gmail = holder['client'] = _gmail_without_vision(user_id)
        details = gmail._get_email_details(gmail_id)
        if not details:
            return None
        row = oneshot_digest._window_email_from_details(gmail_id, details)
        if not row:
            return None
        for key in sl._EVIDENCE_KEYS:
            if key in details and key not in row:
                row[key] = details[key]
        return row
    return fetch


def fetch_sources(store, corpus, ctx, as_of, fetch_original=None,
                  max_fetches=SOURCE_FETCH_MAX, seconds=SOURCE_FETCH_SECONDS):
    """Put the original email behind every open item into `corpus`: from the
    encrypted copy first (no Gmail call), then from Gmail, one at a time,
    bounded in count and time. A source that cannot be had stays missing;
    its item keeps its stored facts and is listed as unverified."""
    need = []
    all_items = store.get('items', {})
    for it in all_items.values():
        if it.get('status') != 'open' or item_over(it, as_of.date(), all_items):
            continue
        for mid in it.get('sources') or []:
            if mid not in corpus and mid not in need:
                need.append(mid)
    stats = {'needed': len(need), 'from_cache': 0, 'fetched': 0, 'missing': []}
    deadline = time.time() + seconds
    fetched = 0
    for mid in need:
        m = cache_get(ctx.user_id, mid, ctx.tz)
        if m is not None:
            corpus[mid] = m
            stats['from_cache'] += 1
            continue
        if mid.startswith(sl._NO_FETCH_PREFIXES) or fetch_original is None \
                or fetched >= max_fetches or time.time() > deadline:
            stats['missing'].append(mid)
            continue
        fetched += 1
        try:
            em = fetch_original(mid)
            m = make_msg(em, ctx.tz) if em else None
        except Exception as e:
            _log(f'could not fetch {mid}: {type(e).__name__}')
            m = None
        if m is None or m.get('ours'):
            stats['missing'].append(mid)
            continue
        corpus[mid] = m
        stats['fetched'] += 1
    return stats


def _relevance(m, ctx):
    low = norm(msg_text(m)[:6000])
    score = sum(2 for n in ctx.names if norm(n) in low)
    score += sum(1 for w in ctx.family_words if len(w) >= 4 and re.search(r'\b' + re.escape(w) + r'\b', low))
    score += 1 if _KID_WORDS.search(msg_text(m)[:4000]) else 0
    score += 2 if m.get('attachments', 'none') != 'none' else 0
    return score


def plan_cold_batches(msgs, ctx, budget=None, max_emails=None):
    """Older kid mail, oldest thread first, in batches of whole threads that
    fit a model call. A mailbox bigger than `max_emails` keeps the most kid-
    relevant mail (the rest is counted, not read). Returns (batches, info)."""
    budget = budget or COLD_BATCH_CHARS
    max_emails = max_emails or COLD_MAX_EMAILS
    pool = [m for m in msgs.values() if not m.get('ours')]
    dropped = 0
    dropped_from = None
    if len(pool) > max_emails:
        ranked = sorted(pool, key=lambda m: (-_relevance(m, ctx), m['when']))
        keep = {m['id'] for m in ranked[:max_emails]}
        dropped = len(pool) - len(keep)
        left_out = [m for m in pool if m['id'] not in keep]
        dropped_from = _utc(min(m['when'] for m in left_out))
        pool = [m for m in pool if m['id'] in keep]
    threads = {}
    for m in pool:
        threads.setdefault(m['thread_id'], []).append(m)
    order = sorted(threads.values(), key=lambda ms: max(x['when'] for x in ms))
    batches, cur, size = [], [], 0
    for ms in order:
        ms.sort(key=lambda x: x['when'])
        sz = sum(len(x['body']) + len(x.get('subject', '')) + 200 for x in ms)
        if cur and size + sz > budget:
            batches.append(cur)
            cur, size = [], 0
        cur += [x['id'] for x in ms]
        size += sz
    if cur:
        batches.append(cur)
    batch_from = [_utc(min(msgs[i]['when'] for i in b)) for b in batches]
    return batches, {'messages': len(pool), 'dropped_for_cap': dropped, 'batches': len(batches),
                     'dropped_from': dropped_from, 'batch_from': batch_from}


# ---------------------------------------------------------------------------
# One step: a cold batch, or the day's read
# ---------------------------------------------------------------------------

def store_summary(store):
    counts = {}
    for it in store.get('items', {}).values():
        counts[it.get('status')] = counts.get(it.get('status'), 0) + 1
    cold = store.get('cold') or {}
    return {'items': counts, 'cursor': store.get('cursor'), 'last_daily': store.get('last_daily'),
            'cold': {'status': cold.get('status'), 'next': cold.get('next', 0),
                     'batches': len(cold.get('batches') or [])},
            'flagged_messages': len(store.get('flagged_msgs') or {}),
            'cached_originals': len(store.get('cached') or {})}


def _apply_report(report, log):
    for key in ('new', 'updated', 'closed', 'moves', 'same_as', 'possible_dup',
                'undecided_new_msgs', 'unsure_moves', 'weak_skips',
                'resurfaced', 'kid_blanked', 'corrected', 'conflicts', 'wording_stripped'):
        report[key] = len(log.get(key) or [])
    report['blanked'] = [list(map(str, b)) for b in (log.get('blanked') or [])][:60]
    report['rejected'] = [list(map(str, b)) for b in (log.get('rejected') or [])][:60]
    report['lists'] = {k: [list(map(str, x)) if isinstance(x, (list, tuple)) else x
                           for x in (log.get(k) or [])][:40]
                       for k in ('new', 'updated', 'closed', 'moves', 'possible_dup',
                                 'unsure_moves', 'kid_blanked', 'weak_skips', 'conflicts',
                                 'wording_stripped')}


def _read_and_apply(store, maps, corpus, ctx, as_of, text, reader, report, user_id):
    """The model call, then the checks. Returns the apply log, or None when
    the answer could not be read (report['error'] says so)."""
    res = reader(text)
    report['usage'] = res.get('usage')
    report['stop_reason'] = res.get('stop_reason')
    report['reader_seconds'] = res.get('seconds')
    try:
        answer = parse_answer(res.get('text'))
    except Exception as e:
        # Only the kind of failure is kept: the text of a parse error can quote the answer.
        report['error'] = f'the reader answer was unreadable: {type(e).__name__}'
        report['unreadable_answer'] = True
        return None
    truncated = res.get('stop_reason') == 'max_tokens'
    if truncated:
        report['truncated_answer'] = True
    log = apply_answer(store, maps, answer, corpus, as_of, ctx, truncated=truncated)
    _apply_report(report, log)
    return log


def _earliest(*isos):
    got = [i for i in isos if i]
    return min(got) if got else None


def _cold_step(db, store, ctx, as_of, now_utc, report, *, gather_cold, fetch_original, reader):
    cold = store.setdefault('cold', {'status': 'pending'})
    if cold.get('status') == 'pending':
        # Planning is its own tick: the Gmail read-back is the heavy part, and
        # a tick makes at most one model call, which the first batch will use.
        emails = (gather_cold or _default_gather_cold)(ctx, as_of.date().isoformat())
        msgs, skipped = usable_messages(emails, ctx)
        batches, info = plan_cold_batches(msgs, ctx)
        cached = 0
        for m in msgs.values():
            if any(m['id'] in b for b in batches) and cache_put(ctx.user_id, m):
                store.setdefault('cached', {})[m['id']] = as_of.date().isoformat()
                cached += 1
        # Mail this read will not look at must not be walked past by the cursor.
        recent_cut = as_of - timedelta(days=30)
        recent_n = sum(1 for m in msgs.values() if m['when'] >= recent_cut) + skipped.get('ours', 0)
        recent_capped = recent_n >= _recent_cap()
        cold.clear()
        cold.update({'status': 'running', 'planned_at': _utc(as_of), 'batches': batches,
                     'next': 0, 'attempts': {}, 'batch_from': info.get('batch_from') or [],
                     'unread_from': _earliest(info.get('dropped_from'),
                                              _utc(recent_cut) if recent_capped else None),
                     'plan': {k: v for k, v in dict(info, skipped=skipped, cached=cached).items()
                              if k not in ('batch_from', 'dropped_from')}})
        report['cold_plan'] = cold['plan']
        if cached < sum(len(b) for b in batches):
            report.setdefault('warnings', []).append(
                'some originals could not be cached; their batch will read what was cached')
            for n, b in enumerate(batches):
                if any(not cache_get(ctx.user_id, i, ctx.tz) for i in b):
                    cold['unread_from'] = _earliest(cold['unread_from'], (cold['batch_from'] or [None] * (n + 1))[n])
        if not batches:
            cold['status'] = 'done'
            store['cursor'] = _cold_cursor(cold)
            save_store(store)
            report['note'] = 'nothing to read back'
            return
        save_store(store)
        report['cold_batch'] = f'0 of {len(batches)}'
        report['note'] = 'planned the read-back; the first batch is read on the next step'
        return
    idx = int(cold.get('next', 0))
    batches = cold.get('batches') or []
    report['cold_batch'] = f'{idx + 1} of {len(batches)}'
    attempts = cold.setdefault('attempts', {})
    attempts[str(idx)] = attempts.get(str(idx), 0) + 1
    save_store(store)                           # an attempt that dies still counts
    if attempts[str(idx)] > MAX_MSG_FAILS:
        cold.setdefault('skipped_batches', []).append(idx)
        _note_unread_batch(cold, idx)
        report['warnings'] = report.get('warnings', []) + [f'cold batch {idx + 1} skipped after repeated failures']
        _finish_cold_batch(store, cold, idx, as_of)
        save_store(store)
        return
    corpus = {}
    for mid in batches[idx]:
        m = cache_get(ctx.user_id, mid, ctx.tz)
        if m is not None:
            corpus[mid] = m
    report['cold_messages'] = {'planned': len(batches[idx]), 'readable': len(corpus)}
    if len(corpus) < len(batches[idx]):
        report.setdefault('warnings', []).append(
            f'{len(batches[idx]) - len(corpus)} cached originals could not be read back; '
            'they are left out of this batch')
        _note_unread_batch(cold, idx)
    fetch_sources(store, corpus, ctx, as_of, fetch_original)
    parent_lines = []
    text, maps = build_bundle_fit(store, corpus, [i for i in batches[idx] if i in corpus], as_of, ctx,
                                  parent_lines, cold=True)
    report['prompt_chars'] = len(text)
    report['messages_shown'] = maps['shown']
    try:
        log = _read_and_apply(store, maps, corpus, ctx, as_of, text, reader, report, ctx.user_id)
    except Exception as e:
        if type(e).__name__ == '_Yield':        # giving way spends no attempt
            attempts[str(idx)] = max(0, attempts.get(str(idx), 1) - 1)
            save_store(store)
        raise
    if log is None:
        save_store(store)
        return
    if maps.get('deferred_new'):
        # The bundle was too big: the newest mail of this batch was left out.
        report['deferred_new'] = len(maps['deferred_new'])
        _note_unread_batch(cold, idx)
    report['undecided_cold'] = [corpus[m]['subject'][:80] for m in maps['new']
                                if m not in set(log['decided']) and m in corpus][:20]
    record_message_meta(store, corpus)
    remember_cached(store, corpus, as_of)
    _finish_cold_batch(store, cold, idx, as_of)
    save_store(store)


def _recent_cap():
    try:
        import oneshot_digest as od
        return int(od.DEEP_SCAN_RECENT_CAP)
    except Exception:
        return 200


def _note_unread_batch(cold, idx):
    """A batch that was skipped or only partly read leaves its oldest mail
    unread: the cursor must not end up past it."""
    starts = cold.get('batch_from') or []
    if idx < len(starts):
        cold['unread_from'] = _earliest(cold.get('unread_from'), starts[idx])


def _cold_cursor(cold):
    """Where the cursor lands when the read-back ends: the day it was planned,
    unless some older mail was never read, in which case one second before it
    (so the daily read picks that mail up)."""
    planned = cold.get('planned_at')
    unread = cold.get('unread_from')
    if not unread:
        return planned
    try:
        back = datetime.fromisoformat(unread) - timedelta(seconds=1)
        return _earliest(planned, back.astimezone(timezone.utc).isoformat())
    except Exception:
        return planned


def _finish_cold_batch(store, cold, idx, as_of):
    cold['next'] = idx + 1
    if cold['next'] >= len(cold.get('batches') or []):
        cold['status'] = 'done'
        store['cursor'] = _cold_cursor(cold)
        expire_over_items(store, as_of.date())
        prune_cache(store, as_of)


UNREADABLE_DAYS = 3             # days of unreadable answers before the batch is split
CONTEXT_FETCH_MAX = 30          # decided thread-mates fetched as context in one run


def _hold_before_times(store, times):
    """Keep the cursor one second before the oldest of `times`."""
    if not times:
        return
    bound = _utc(min(times) - timedelta(seconds=1))
    if store.get('cursor') and store['cursor'] > bound:
        store['cursor'] = bound


def note_fetch_failures(store, ctx, day, report):
    """Messages Gmail listed but whose detail could not be fetched. Each holds
    the cursor in front of it (it is neither read nor passed); one that fails
    on FETCH_FAIL_DAYS different days is flagged and passed. Returns the
    times the cursor must stay in front of."""
    fails = store.setdefault('fetch_fails', {})
    failed = dict(getattr(ctx, 'fetch_failed', None) or {})
    for mid in [k for k in fails if k not in failed]:
        fails.pop(mid, None)                 # it came through this time
    held = []
    for mid, when in failed.items():
        rec = fails.setdefault(mid, {'days': 0, 'last_day': None})
        if rec['last_day'] != day:
            rec['days'] += 1
            rec['last_day'] = day
        if rec['days'] >= FETCH_FAIL_DAYS:
            store.setdefault('flagged_msgs', {})[mid] = {
                'subject': None, 'from': None, 'fails': rec['days'], 'why': 'detail fetch failed'}
            fails.pop(mid, None)
            report['flagged_fetch_failed'] = report.get('flagged_fetch_failed', 0) + 1
            continue
        held.append(when or (datetime.now(timezone.utc) - timedelta(days=COLD_DAYS)))
    if failed:
        report['fetch_failed'] = len(failed)
    return held


def load_decided_context(ctx, new, corpus, fetch_original):
    """Thread-mates of NEW mail that the reader already decided were not
    fetched with the window. They are put back in the corpus as context only
    (from the encrypted originals when there is a copy, else one fetch each,
    bounded), so a bare "Yes!" reply keeps the invitation it answers. They are
    never new: the reader is not asked to decide them again."""
    threads = {m['thread_id'] for m in new.values()}
    wanted = []
    for t in threads:
        wanted.extend(i for i in (ctx.decided_context or {}).get(t, []) if i not in corpus)
    got = fetched = 0
    for mid in wanted[:CONTEXT_FETCH_MAX * 2]:
        m = cache_get(ctx.user_id, mid, ctx.tz)
        if m is None and fetched < CONTEXT_FETCH_MAX and fetch_original is not None \
                and not mid.startswith(sl._NO_FETCH_PREFIXES):
            fetched += 1
            try:
                em = fetch_original(mid)
                m = make_msg(em, ctx.tz) if em else None
            except Exception as e:
                _log(f'could not fetch thread context {mid}: {type(e).__name__}')
                m = None
        if m is not None and not m.get('ours'):
            corpus[mid] = m
            got += 1
    return {'wanted': len(wanted), 'loaded': got}


def _hold_before(store, msgs):
    """Keep the cursor from standing at or past the oldest of `msgs`."""
    if not msgs:
        return
    oldest = min(m['when'] for m in msgs)
    bound = _utc(oldest - timedelta(seconds=1))
    if store.get('cursor') and store['cursor'] > bound:
        store['cursor'] = bound


def _note_unreadable(store, new_ids, corpus, day, report):
    """An unreadable answer is retried tomorrow. After UNREADABLE_DAYS days of
    it for the same first message the batch is halved (newest half waits);
    a single message that is unreadable that long alone is flagged and passed,
    so one poison message cannot stall the mailbox."""
    ordered = [i for i in new_ids if i in corpus]
    if not ordered:
        return
    first = ordered[0]
    u = store.get('unreadable') or {}
    if u.get('first') == first:
        if u.get('last_day') != day:
            u['days'] = int(u.get('days', 0)) + 1
            u['last_day'] = day
    else:
        u = {'first': first, 'days': 1, 'last_day': day}
    store['unreadable'] = u
    if u['days'] < UNREADABLE_DAYS:
        return
    if len(ordered) <= 1:
        store.setdefault('flagged_msgs', {})[first] = {
            'subject': corpus[first].get('subject'), 'from': corpus[first].get('from'),
            'fails': u['days'], 'why': 'unreadable answer'}
        here = _utc(corpus[first]['when'])
        if not store.get('cursor') or here > store['cursor']:
            store['cursor'] = here
        store.pop('unreadable', None)
        store.pop('batch_limit', None)
        report['flagged_unreadable'] = 1
    else:
        store['batch_limit'] = max(1, len(ordered) // 2)
        report['batch_halved_to'] = store['batch_limit']


def _reach(store, end):
    """A slice that was read in full (nothing in it left undecided) has seen
    every message up to its end, so the cursor may stand there."""
    cur = store.get('cursor')
    here = _utc(end)
    if not cur or here > cur:
        store['cursor'] = here


def _daily_step(db, store, ctx, as_of, now_utc, report, *, force, gather_new, fetch_original,
                reader, render, parent_actions_fn):
    local_date = as_of.date().isoformat()
    rerender = False
    if store.get('last_daily') == local_date and not force:
        if store.get('rendered_on') == local_date:
            report['note'] = 'already read today'
            report['skipped'] = True
            return
        # The paid read is kept, but its letter was never saved: print it
        # again from the store. No Gmail read, no model call.
        rerender = True
    report['expired'] = expire_over_items(store, as_of.date())
    actions = []
    try:
        actions = parent_actions_fn(db, ctx.user_id, local_date) if parent_actions_fn else []
    except Exception as e:
        _log(f'parent actions unreadable (non-fatal): {type(e).__name__}')
    report['parent_reopened'] = reopen_undone_parent_actions(store, actions, local_date)
    report['parent_closed'] = mark_parent_decisions(store, actions, local_date)
    if rerender:
        report['rerender'] = True
        report['note'] = 'printed again from the saved read; no new model call'
        save_store(store)
        _render_day(db, store, ctx, as_of, report, render, int(store.get('last_email_count') or 0))
        return
    ctx.gather_end, ctx.gather_unresolved = None, False
    ctx.fetch_failed, ctx.decided_context = {}, {}
    emails = (gather_new or _default_gather_new)(ctx, store, now_utc)
    if ctx.gather_unresolved:
        # Even a thin slice held more mail than one read can take: reading the
        # newest of it would walk the cursor past mail nobody saw.
        report['error'] = 'too much mail in one window to read safely; nothing was read'
        return
    gathered, skipped = usable_messages(emails, ctx)
    cursor = datetime.fromisoformat(store['cursor']) if store.get('cursor') else None
    if cursor is not None and cursor.tzinfo is None:
        cursor = cursor.replace(tzinfo=timezone.utc)
    seen = store.get('decisions') or {}
    end = ctx.gather_end
    new = {k: m for k, m in gathered.items()
           if (cursor is None or m['when'].astimezone(timezone.utc) > cursor)
           and (end is None or m['when'].astimezone(timezone.utc) <= end)
           and k not in seen}
    # After days of unreadable answers the batch is halved: the newer mail waits.
    limit_deferred = []
    limit = store.get('batch_limit')
    if limit and len(new) > int(limit):
        ordered = sorted(new, key=lambda i: (new[i]['when'], i))
        limit_deferred = ordered[int(limit):]
        new = {k: new[k] for k in ordered[:int(limit)]}
        report['batch_limit'] = int(limit)
    corpus = dict(gathered)
    if end is not None:
        report['gather'] = {'read_until': _utc(end), 'more_mail_waiting': True}
    report['emails'] = {'gathered': len(gathered), 'new': len(new), 'skipped': skipped}
    src = fetch_sources(store, corpus, ctx, as_of, fetch_original)
    report['sources'] = {k: (v if not isinstance(v, list) else len(v)) for k, v in src.items()}
    report['thread_context'] = load_decided_context(ctx, new, corpus, fetch_original)
    held_times = note_fetch_failures(store, ctx, local_date, report)
    log = None
    if new:
        parent_lines = sl._parent_action_lines(actions)[:60]
        text, maps = build_bundle_fit(store, corpus, list(new), as_of, ctx, parent_lines)
        report['prompt_chars'] = len(text)
        report['messages_shown'] = maps['shown']
        deferred = list(limit_deferred) + list(maps.get('deferred_new') or [])
        if deferred:
            report['deferred_new'] = len(deferred)
        log = _read_and_apply(store, maps, corpus, ctx, as_of, text, reader, report, ctx.user_id)
        if log is None:
            # An answer that cannot be read says nothing about any message: no
            # failure is counted against them and the cursor stays where it is
            # (the day's own attempt count bounds the retries). Days of this
            # for the same first message split the batch, then flag the message.
            _note_unreadable(store, maps['new'], corpus, local_date, report)
            save_store(store)
            return
        store.pop('unreadable', None)
        store.pop('batch_limit', None)
        # An answer cut off at the token limit parsed, but the messages it never
        # reached were not decided by anyone: stop there without blaming them.
        adv = advance_cursor(store, corpus, maps['new'], log['decided'],
                             count_failures=not report.get('truncated_answer'))
        report['cursor'] = adv
        if deferred:
            # Mail set aside this run (too big a bundle, or a halved batch) was
            # never shown to the reader: the cursor stays one second before it.
            _hold_before(store, [corpus[i] for i in deferred if i in corpus])
        elif end is not None and adv['stopped_at'] is None and not held_times:
            _reach(store, end)
    else:
        report['reader'] = 'skipped: no new mail'
        if end is not None and not held_times:
            _reach(store, end)
    _hold_before_times(store, held_times)
    record_message_meta(store, corpus)
    remember_cached(store, corpus, as_of)
    report['cache_pruned'] = prune_cache(store, as_of)
    closed_stale(store, as_of.date())
    store['last_daily'] = local_date
    store['last_email_count'] = len(gathered)
    store.pop('rendered_on', None)
    runs = store.setdefault('runs', [])
    runs.append({'on': local_date, 'stage': 'daily', 'new': report.get('new', 0),
                 'updated': report.get('updated', 0), 'closed': report.get('closed', 0),
                 'blanked': len(report.get('blanked') or []),
                 'usd': (report.get('usage') or {}).get('estimated_usd')})
    del runs[:-KEEP_RUNS]
    save_store(store)                       # the paid read is kept before anything is rendered
    _render_day(db, store, ctx, as_of, report, render, len(gathered))


def _accounting(rows, report):
    """Everything that is held back or shown with a caveat, counted, so
    nothing is deferred silently."""
    report['accounting'] = {
        'late_todos': sum(1 for r in rows if r.get('late')),
        'to_confirm': sum(1 for r in rows if r.get('uncertain')),
        'old_undated_todos': sum(1 for r in rows if r.get('old_undated')),
        'expired_today': report.get('expired', 0)}


def _render_day(db, store, ctx, as_of, report, render, email_count):
    """The letter: today's layout, read-only, from the store. A letter that
    does not keep what the store holds (a missing row, a wrong date or time)
    is a FAILED run, not a quiet one."""
    today = as_of.date()
    parsed, meta = items_to_parsed(store, today, ctx, email_count=email_count)
    rows = display_rows(store, today)
    report['rows'] = len(meta)
    _accounting(rows, report)
    if not meta:
        report['note'] = 'no open, due items to print'
        return
    now_local = as_of.replace(tzinfo=None)
    html, text, subject, attempts = (render or render_letter)(db, ctx.user_id, parsed, now_local)
    report['subject'] = subject
    report['write_attempts'] = attempts
    cons = conservation(meta, rows, html, text, today, store=store)
    report['conservation'] = cons
    report['_html'], report['_text'], report['_subject'] = html, text, subject
    if not cons['ok']:
        report['error'] = ('the letter does not keep what the store holds: '
                           f"{len(cons['missing'])} missing, {len(cons['wrong_date'])} wrong date, "
                           f"{len(cons['wrong_time'])} wrong time, {cons['ungraded']} ungraded")


def mark_rendered(user_id, user_email, local_date):
    """The day's letter AND report are saved: only now is the day done. A
    run that read the mail but could not save its letter is printed again
    from the store, with no new model call."""
    store = load_store(user_id, user_email)
    store['rendered_on'] = local_date
    return save_store(store)


def run_step(db, user_id, user_email, *, now_utc=None, execute=False, force=False,
             model=None, gather_cold=None, gather_new=None, fetch_original=None,
             reader=None, render=None, parent_actions_fn=read_parent_actions):
    """Advance one family by exactly one step: a cold batch (until the
    120-day read-back is finished) or the day's read. Nothing is mailed and
    nothing is written to a customer table; the only writes are the
    family's own store and the encrypted originals behind its items.
    Dry (`execute=False`): reports what would run, reads no mail, calls no
    model. Never raises; `error` in the report says what went wrong."""
    started = time.time()
    now_utc = now_utc or datetime.now(timezone.utc)
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    model = model or reader_model()
    report = {'user': user_email, 'user_id': str(user_id), 'execute': bool(execute), 'model': model,
              'at': now_utc.isoformat(), 'ok': False, 'pictures_not_read': PICTURES_NOTE}
    try:
        user = db.get_user(user_id) or {}
        tz = zone_for(user.get('timezone'))
        children = [c for c in (db.get_user_children(user_id) or []) if c.get('name')]
        ctx = Ctx(user_id, user.get('email') or user_email, tz, children)
        as_of = now_utc.astimezone(tz)
        store = load_store(user_id, ctx.email)
        store['user_id'], store['email'] = str(user_id), ctx.email
        stage = 'cold' if (store.get('cold') or {}).get('status') != 'done' else 'daily'
        report.update(stage=stage, local_date=as_of.date().isoformat(), store=store_summary(store))
        if not execute:
            report['ok'] = True
            report['dry_run'] = True
            return report
        if reader is None:
            reader = lambda text: call_reader(text, model=model, user_id=user_id)  # noqa: E731
        if fetch_original is None:
            fetch_original = _default_fetch_original(user_id)
        if stage == 'cold':
            _cold_step(db, store, ctx, as_of, now_utc, report, gather_cold=gather_cold,
                       fetch_original=fetch_original, reader=reader)
        else:
            _daily_step(db, store, ctx, as_of, now_utc, report, force=force, gather_new=gather_new,
                        fetch_original=fetch_original, reader=reader, render=render,
                        parent_actions_fn=parent_actions_fn)
        report['store_after'] = store_summary(store)
        report['ok'] = not report.get('error')
    except Exception as e:
        report['error'] = f'{type(e).__name__}: {e}'[:300]
        _log(f'step failed for {user_email}: {report["error"]}')
    report['seconds'] = round(time.time() - started, 1)
    return report


# ---------------------------------------------------------------------------
# Shadow artifacts: the rendered HTML, the run report and a store snapshot,
# in the same report store the other shadows use (/admin/oneshot-shadows)
# ---------------------------------------------------------------------------

def _run_tag(user_email):
    return sl._run_tag(user_email)


_REASON_CODES = (
    (r'^no evidence', 'no_evidence'), (r'^quote not in message', 'quote_not_in_message'),
    (r'^quote sits in a reply', 'quote_in_reply_header'), (r'^quote is only inside', 'quote_only_quoted'),
    (r'^her own sent words', 'own_words'), (r'^a question or proposal', 'question'),
    (r'^our own letter', 'our_letter'), (r'^weekday ', 'weekday_mismatch'),
    (r'^deadline quote has no', 'no_deadline_word'), (r'is a deadline in the quote', 'deadline_not_event_day'),
    (r'is not the deadline in the quote', 'deadline_role_not_proven'),
    (r'^place not in message', 'place_not_in_message'), (r'^repeat', 'repeat_not_proven'),
    (r'^time .* not in quote', 'time_not_in_quote'), (r'^date .* not read from quote', 'date_not_in_quote'),
    (r'is not text$', 'not_text'))


def reason_code(why):
    """A fixed word for why a fact failed its check. The reason text itself
    can carry the fact's value or the quote, so the saved report keeps only
    this code."""
    low = str(why or '')
    for pattern, code in _REASON_CODES:
        if re.search(pattern, low):
            return code
    return 'other'


_REPORT_KEEP = (
    'user', 'user_id', 'execute', 'model', 'at', 'ok', 'stage', 'local_date', 'seconds', 'reader_seconds',
    'stop_reason', 'usage', 'prompt_chars', 'messages_shown', 'deferred_new', 'rows', 'expired',
    'parent_closed', 'parent_reopened', 'emails', 'sources', 'cold_batch', 'cold_plan', 'cold_messages', 'cache_pruned',
    'truncated_answer', 'unreadable_answer', 'note', 'pictures_not_read', 'batch_limit', 'batch_halved_to',
    'flagged_unreadable', 'thread_context', 'fetch_failed', 'flagged_fetch_failed', 'dry_run', 'skipped', 'reader', 'gather',
    'new', 'updated', 'closed', 'moves', 'same_as', 'possible_dup', 'undecided_new_msgs', 'unsure_moves',
    'weak_skips', 'resurfaced', 'kid_blanked', 'corrected', 'conflicts', 'wording_stripped',
    'accounting', 'rerender', 'store', 'store_after')


def scrub_report(report):
    """The run report as it is SAVED: counts, ids and fixed codes only.
    Never a quote, subject, sender, title or the value of a blanked fact."""
    out = {k: report[k] for k in _REPORT_KEEP if k in report}
    if report.get('error'):
        out['error'] = str(report['error'])[:160]
    out['blanked'] = [{'field': b[1], 'why': reason_code(b[3])}
                      for b in (report.get('blanked') or []) if isinstance(b, (list, tuple)) and len(b) >= 4]
    out['rejected'] = len(report.get('rejected') or [])
    cur = report.get('cursor')
    if isinstance(cur, dict):
        out['cursor'] = {k: cur.get(k) for k in ('cursor', 'passed', 'stopped_at')}
        out['cursor']['flagged'] = len(cur.get('flagged') or [])
    cons = report.get('conservation')
    if isinstance(cons, dict):
        out['conservation'] = {'rows': cons.get('rows'), 'printed': cons.get('printed'),
                               'deferred': len(cons.get('deferred') or []),
                               'unaccounted': len(cons.get('unaccounted') or []), 'ok': cons.get('ok'),
                               'status': cons.get('status'), 'missing': len(cons.get('missing') or []),
                               'wrong_date': len(cons.get('wrong_date') or []),
                               'wrong_time': len(cons.get('wrong_time') or []),
                               'uncertain': cons.get('uncertain'), 'ungraded': cons.get('ungraded'),
                               'late': cons.get('late')}
    out['write_attempts'] = len(report.get('write_attempts') or [])
    out['warnings'] = len(report.get('warnings') or []) if isinstance(report.get('warnings'), list) else 0
    out['undecided_cold'] = len(report.get('undecided_cold') or [])
    return out


def scrub_store(store):
    """The item store as it is SAVED beside the report: item ids with their
    kind, status, dates and which facts exist; counts for the rest. No
    titles, quotes, subjects or senders."""
    items = {}
    for iid, it in (store.get('items') or {}).items():
        items[iid] = {
            'kind': it.get('kind'), 'status': it.get('status'), 'certainty': it.get('certainty'),
            'first_seen': it.get('first_seen'), 'closed_on': it.get('closed_on'),
            'facts': sorted(k for k, f in (it.get('facts') or {}).items() if f),
            'to_confirm': sorted(((it.get('flags') or {}).get('conflicts') or {}).keys()),
            'sources': list(it.get('sources') or []), 'moves': len(it.get('moves') or []),
            'skipped_days': len(it.get('skip_dates') or [])}
    cold = store.get('cold') or {}
    return {'version': store.get('version'), 'cursor': store.get('cursor'), 'last_daily': store.get('last_daily'),
            'cold': {'status': cold.get('status'), 'next': cold.get('next', 0),
                     'batches': len(cold.get('batches') or []),
                     'skipped_batches': list(cold.get('skipped_batches') or [])},
            'items': items, 'flagged_msgs': {k: (v or {}).get('fails') for k, v in
                                             (store.get('flagged_msgs') or {}).items()},
            'cached': len(store.get('cached') or {}), 'runs': list(store.get('runs') or [])}


def save_artifacts(user_email, report, store=None, now=None):
    """Store the letter's HTML (listed under /admin/oneshot-shadows) and one
    JSON next to it (`<stamp>_<family>.verified.json`: the run report and a
    snapshot of the item store, both scrubbed to counts and ids). Each file is
    read back before it counts as saved. Returns {'html': where, 'json':
    where, 'errors': [...], 'ok': bool}; `ok` is True only when the letter
    (when one was printed) AND the report are saved and readable. Never
    raises."""
    out = {'errors': []}
    report = dict(report)
    html = report.pop('_html', None)
    report.pop('_text', None)
    subject = report.pop('_subject', None) or 'DailyNest'
    try:
        import oneshot_digest as od
        import report_store
    except Exception as e:
        out['errors'].append(f'report store unavailable: {type(e).__name__}')
        out['ok'] = False
        _log(f'artifacts not saved: {type(e).__name__}')
        return out
    folder = od.shadow_artifact_dir()
    if html:
        try:
            where = od.save_shadow_artifact(user_email, '[verified reader] ' + subject, html)
            name = os.path.basename(str(where))
            back = report_store.get(f'{od.SHADOW_REPORT_NAMESPACE}/{name}', fallback_dir=folder)
            if where and back:
                out['html'] = where
            else:
                out['errors'].append('the letter was written but could not be read back')
        except Exception as e:
            out['errors'].append(f'the letter was not saved: {type(e).__name__}')
    try:
        stamp = (now or datetime.now()).strftime('%Y-%m-%dT%H%M%S')
        snapshot = scrub_store(store) if store is not None else None
        key = f'{od.SHADOW_REPORT_NAMESPACE}/{stamp}_{_run_tag(user_email)}.verified.json'
        where = report_store.put(
            key, json.dumps({'report': scrub_report(report), 'store': snapshot}, sort_keys=True, default=str),
            'application/json', fallback_dir=folder)
        if where and report_store.get(key, fallback_dir=folder):
            out['json'] = where
        else:
            out['errors'].append('the run report was not saved')
    except Exception as e:
        out['errors'].append(f'the run report was not saved: {type(e).__name__}')
    out['ok'] = not out['errors'] and 'json' in out and (not html or 'html' in out)
    if out['errors']:
        _log(f'artifacts not fully saved: {out["errors"]}')
    return out


def latest_report(user_email):
    """The newest saved `.verified.json` for this family, or None."""
    try:
        import oneshot_digest as od
        import report_store
        suffix = f'_{_run_tag(user_email)}.verified.json'
        folder = od.shadow_artifact_dir()
        items = report_store.list(f'{od.SHADOW_REPORT_NAMESPACE}/', limit=1000,
                                  fallback_dir=folder, recursive=False)
        keys = sorted((i['key'] for i in items if i['key'].endswith(suffix)), reverse=True)
        for key in keys[:3]:
            data = report_store.get(key, fallback_dir=folder)
            if data:
                return {'key': key, 'data': json.loads(data.decode('utf-8', errors='replace'))}
    except Exception as e:
        _log(f'latest report unreadable (non-fatal): {type(e).__name__}')
    return None
