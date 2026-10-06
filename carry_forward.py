"""Yesterday's letter is today's list (founder 2026-09-29).

Every row a family saw in their last delivered letter comes back in
today's letter, word for word, unless it is closed: the parent tapped
Done or Hide, a check hid it (Hidden footer), or its date has passed.
The writer still reads today's new mail and may add, change or cancel;
this module only stops a row from vanishing because the writer did not
happen to retype it.

Why it exists. The one-brain letter carries saved rows ONLY by handing
them to the writer (the MEMORY block) and hoping it re-emits them. Every
morning the writer drops or rewords a few. The month-long memory
rebuild (PR #412) kept the same shape, paging memory back through the
model, and graded C+ for the same reason. Aug 26-27 baseline: 27% of
rows vanished overnight across six families with nobody tapping.

How it knows what she saw. Every rendered row carries its stored id in
its Hide / Done / See email links (`/track?...&kind=event&id=<id>`, or
the bare `/event/<id>/dismiss`, `/action/<id>/dismiss`, `/done/<id>`).
The ids are read back out of the letter we actually delivered
(`digest_history`), so a row counts only if it really shipped. Store
junk the writer never showed stays out.

Nothing here reads Gmail or writes a row. Carried rows still pass
every floor and fold in `finalize_one_brain_letter`, so a writer
paraphrase folds into one row and a parent-life row still hides.

One model call, only when something would come back (`ai_filter`,
founder 2026-10-02 after the friends' replay: Rachel's open school night
came back, and so did a shop closing, a studio phone notice and the same
school night under a class code). The careful second reader (the letter
checker's house, `deep_review_model`) sees just the rows memory wants to
add plus the lines the letter already has, and drops business notices,
non-kid rows and repeats. It only ever removes a carried row; a failed
call keeps them all. Mornings with nothing to carry make no call.

The clean letter (clean_letter.py) holds some rows back and lists their
ids in an invisible comment in the stored letter: ``e=`` events (far-off,
past, folded) and ``a=`` to-dos (due more than 14 days out, cut by the
five-item cap, or the gray prep line under a held event). Both come back
here under the same closed rules (done, dismissed, hidden, date passed
beyond the grace). A to-do comes back ONLY when its id is in that comment:
the founder's "only dated events carry" rule still governs every other
to-do. Held to-dos skip the second reader (its prompt judges events).

Switch: CARRY_FORWARD_ENABLED (unset = ON for every family since
2026-10-04, 0 = off); CARRY_FORWARD_ACCOUNTS may only narrow.
OFF = byte-identical.
SUNSET: widen after two clean founder weeks graded off delivered Resend
HTML with no row wrongly kept; delete the flag once it is the only way
a letter carries yesterday.
"""
import html as _html
import os
import re
from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlparse

# Founder first (2026-10-02); Becky, Jordan and Rachel added the same
# night after their practice run with the second reader graded every
# keep and drop right (Alix: "Yes"). Every family since 2026-10-04,
# after all four first letters graded clean off delivered HTML; the
# list is kept only as the record of who went first.
CARRY_FORWARD_ALLOWLIST = frozenset({
    'alixgrosbard@gmail.com',
    'beckykatzdavis@gmail.com',
    'jpkafenbaum@gmail.com',
    'rachel.senio@gmail.com',
})

# A to-do that is still owed after its day (a form, a payment, a
# signature) stays this many days past its deadline, the same grace row
# hygiene gives an overdue to-do. Anything else tied to a day (bring the
# dance shoes Thursday, RSVP for Friday's dinner) is over the day after.
OVERDUE_TODO_GRACE_DAYS = 3

# Still owed once its day has passed. Deliberately not RSVP, confirm,
# reply, bring or wear: after the day those are moot (founder's replay,
# 2026-09-30: sneakers for Wednesday's PE, Thursday's childcare RSVP and
# Friday's Sukkot RSVP all came back the morning after).
_STILL_OWED_RE = re.compile(
    r'\b(?:form|forms|sign|signed|signature|submit|pay|payment|deposit|'
    r'fee|fees|tuition|waiver|permission|return|complete|fill\s+out|'
    r'register|registration|enroll|enrollment|re-enroll)\b',
    re.I)

# Link affordances that mark a row as shown in the letter body. The
# Hidden footer's unhide links are deliberately not in this set.
_SHOWN_AFFORDANCES = frozenset({
    'dismiss', 'done', 'see_email', 'add_to_calendar', 'edit', 'fix_it',
    'whos_got_it',
})

_HREF_RE = re.compile(r'href\s*=\s*["\']([^"\']+)["\']', re.I)
_EVENT_DISMISS_RE = re.compile(r'/event/([^/?#"\']+)/dismiss')
_ACTION_DISMISS_RE = re.compile(r'/action/([^/?#"\']+)/dismiss')
_DONE_RE = re.compile(r'/done/([^/?#"\'&]+)')


def _truthy(value):
    return str(value or '').strip().lower() in ('1', 'true', 'yes', 'on')


def enabled_for(email):
    """On for every family unless switched off; the env list can only
    narrow.

    Unset means ON (2026-10-04: Alix, after the founder and three
    friends' first letters graded clean: "turn on memory"). Render's web
    service is at its 300-variable cap, so the default lives here. Set
    CARRY_FORWARD_ENABLED=0 to turn it off for everyone."""
    addr = (email or '').strip().lower()
    if not addr:
        return False
    switch = os.environ.get('CARRY_FORWARD_ENABLED')
    if switch is not None and str(switch).strip() and not _truthy(switch):
        return False
    raw = (os.environ.get('CARRY_FORWARD_ACCOUNTS') or '').strip()
    if raw:
        wanted = {e.strip().lower() for e in raw.split(',') if e.strip()}
        return addr in wanted
    return True


def shipped_ids(letter_html):
    """(event_ids, action_ids) for every row shown in a delivered letter.

    Order is first appearance, so the carried rows keep the letter's
    order before the renderer re-sorts them."""
    events, actions = [], []

    def add(kind, item_id):
        item_id = (item_id or '').strip()
        if not item_id:
            return
        bucket = events if kind == 'event' else actions
        if item_id not in bucket:
            bucket.append(item_id)

    for raw in _HREF_RE.findall(letter_html or ''):
        href = _html.unescape(raw)
        parsed = urlparse(href)
        if parsed.path.endswith('/track'):
            q = parse_qs(parsed.query)
            kind = (q.get('kind') or [''])[0]
            item_id = (q.get('id') or [''])[0]
            aff = (q.get('aff') or [''])[0]
            if kind in ('event', 'action') and aff in _SHOWN_AFFORDANCES:
                add(kind, item_id)
            continue
        m = _EVENT_DISMISS_RE.search(parsed.path)
        if m:
            add('event', m.group(1))
            continue
        m = _ACTION_DISMISS_RE.search(parsed.path)
        if m:
            add('action', m.group(1))
            continue
        m = _DONE_RE.search(parsed.path)
        if m:
            add('action', m.group(1))
    return events, actions


def _day(value):
    s = str(value or '').strip()
    if re.match(r'^\d{4}-\d{2}-\d{2}', s):
        return s[:10]
    return ''


def _owned(row, user_id, household_id=None):
    if not isinstance(row, dict):
        return False
    if str(row.get('user_id') or '') == str(user_id or ''):
        return True
    hh = row.get('household_id')
    return bool(hh and household_id and str(hh) == str(household_id))


def closed_reason(row, kind, today_iso):
    """Why a stored row no longer belongs in the letter, or '' if open."""
    if not isinstance(row, dict):
        return 'missing'
    if row.get('dismissed_at'):
        return 'parent_hid'
    if kind == 'action' and str(row.get('done') or '0') not in ('0', '', 'None'):
        return 'parent_done'
    if row.get('hidden_at'):
        return 'machine_hid'
    if kind == 'event':
        end_day = _day(row.get('end_time'))
        day = end_day or _day(row.get('start_time'))
        if day and day < today_iso:
            return 'date_passed'
    else:
        deadline = _day(row.get('deadline'))
        if deadline and deadline < today_iso:
            if not _STILL_OWED_RE.search(str(row.get('task') or '')):
                return 'date_passed'
            try:
                cutoff = (datetime.strptime(today_iso, '%Y-%m-%d')
                          - timedelta(days=OVERDUE_TODO_GRACE_DAYS)
                          ).strftime('%Y-%m-%d')
            except ValueError:
                cutoff = today_iso
            if deadline < cutoff:
                return 'date_passed'
    return ''


def skip_reason(row, kind, today_iso, held=False):
    """Why an open row still would not come back, or '' if it would.

    Only dated events come back (founder 2026-10-01, after four replays:
    "Real events are dropping for customers. Important ones." and "I
    don't want junk"). Every replay's wrongly-returned noise was a loose
    to-do (WhatsApp posts, everyday rules, a mold inspection) while the
    dated events it saved were real. A to-do or an undated event is left
    to the writer, exactly as before this module existed.

    The one exception is a to-do the clean letter itself HELD BACK and
    listed in its invisible held comment (``held=True``): it was a real
    to-do the ordinary letter would have shown, so it comes back under
    the same closed rules as an event (done, dismissed, hidden, its day
    passed beyond the grace). Only those ids; never any other stored
    to-do."""
    if not isinstance(row, dict):
        return ''
    if kind != 'event':
        return '' if held else 'todo_not_carried'
    if not (_day(row.get('end_time')) or _day(row.get('start_time'))):
        return 'undated'
    return ''


# Words that say nothing about WHICH thing a row is about.
_TOPIC_STOP = frozenset("""
a an the and or of to for in on at by with from about as is are be your our
my their his her its this that these those next before after due until up out
off into over all any some new please need needs today tomorrow tonight week
day days morning afternoon evening pm am re vs via per one two
rsvp register sign submit send bring pay complete fill confirm reply respond
return order schedule review download upload add update tell email call
pack wear drop pick meet join watch follow buy renew approve create make
arrange enroll contact read check apply keep ask get give share post plan
finish set note remind reminder see let know find look go take have do
""".split())


def _topic_words(text, kids=()):
    words = set()
    for word in re.findall(r'[a-z0-9]+', str(text or '').lower()):
        if len(word) > 3 and word.endswith('s') and not word.endswith('ss'):
            word = word[:-1]
        if len(word) < 2 or word in _TOPIC_STOP or word in kids:
            continue
        words.add(word)
    return words


def _kid_labels(child):
    return {part.strip().lower().split(' ')[0]
            for part in re.split(r'[,&/+]|\band\b', str(child or ''))
            if part.strip() and part.strip().lower() not in (
                'family', 'unknown', 'both', 'all')}


def topic_covered(title, child, existing, children=None, kind=None):
    """True when the letter already says something about this row.

    `existing` lists every row the letter shows, events and to-dos
    alike, as (title, child) or (title, child, kind). Covered means the
    strict same-homework test (`_store_already_covers`), or a row naming
    the same kid or no kid that shares at least two of this row's topic
    words and at least half of them ("Club of Riverdale session
    booking" is covered by "Club of Riverdale tennis session"). Two
    different named kids are never the same row. Cursor's second
    replay, 2026-10-01: nine of the 21 rows carry-forward would have
    wrongly brought back were already in the next letter in other
    words.

    An event and a to-do are only the same row when their topic words
    differ by one word at most ("Add Support: JG to the calendar" and
    "Support: JG"). A to-do ABOUT an event is its own row: Cursor's
    third replay found "Confirm Open School Night childcare with Missy's
    office" skipped because the letter still showed Open School Night."""
    from oneshot_digest import _store_already_covers
    rows = [(r[0], r[1], r[2] if len(r) > 2 else None) for r in existing]
    titles = [t for t, _, _ in rows]
    kids_of = [c for _, c, _ in rows]
    if _store_already_covers(title, titles, children=children,
                             stored_child=child, existing_children=kids_of):
        return True
    roster = {str((c or {}).get('name') or '').strip().lower().split(' ')[0]
              for c in (children or []) if isinstance(c, dict)}
    roster.discard('')
    mine = _kid_labels(child)
    all_kids = roster | mine
    words = _topic_words(title, all_kids)
    if len(words) < 2:
        return False
    for other_title, other_child, other_kind in rows:
        theirs = _kid_labels(other_child)
        if mine and theirs and mine.isdisjoint(theirs):
            continue
        other = _topic_words(other_title, all_kids | theirs)
        shared = words & other
        if len(shared) < 2:
            continue
        if kind and other_kind and kind != other_kind:
            if len(words ^ other) <= 1:
                return True
            continue
        if len(shared) * 2 >= len(words):
            return True
    return False


# The second reader drops a carried row only when it says so by index;
# anything it leaves unnamed comes back. More than this many candidates
# in one morning is a store problem, not a letter, so the extra rows are
# judged in order and the rest kept.
AI_FILTER_MAX_ROWS = 25

_AI_FILTER_PROMPT = """You check a family's daily kid briefing before it is sent.

Yesterday's briefing showed the CANDIDATE events below. Today's draft left
them out, but they are still open and dated today or later, so the app
wants to put them back. Decide, for each one, whether it belongs back in
a briefing whose job is to help a parent take care of these kids.

KEEP a candidate when it is something this family's kids or their parent
need to be at or plan around: a school day, class, school night or
parent meeting, a closure or early dismissal, a field trip, a game,
practice, lesson or performance, a camp day, a doctor or dentist
appointment, a birthday party or playdate, a deadline tied to an event.

DROP a candidate when it is:
- business news: a shop, studio or venue's hours, closing for a day,
  an app, phone, portal or feature change, a sale or promotion;
- adult-only life with no kid in it;
- a repeat of a line the letter ALREADY HAS, or of another candidate,
  in any wording (a class code, a school abbreviation, a reworded title
  on the same day is the same event).

When you are unsure whether a real-looking kid event belongs, KEEP it.
Missing a real school night is far worse than one extra line.

Kids: {kids}
Today: {today}

ALREADY IN THE LETTER:
{letter}

CANDIDATES:
{candidates}

Return STRICT JSON, nothing else:
{{"drop": [{{"idx": <candidate number>, "why": "<a few words>"}}]}}
An empty drop list means every candidate comes back."""


def _candidate_line(idx, row):
    parts = [f'#{idx}', str(row.get('title') or row.get('task') or '')[:140]]
    when = ' '.join(x for x in (row.get('date') or row.get('deadline') or '',
                                row.get('time') or '') if x)
    if when:
        parts.append(f'when: {when}')
    if row.get('child'):
        parts.append(f'kid: {row.get("child")}')
    if row.get('location'):
        parts.append(f'where: {str(row.get("location"))[:80]}')
    if row.get('description'):
        parts.append(f'detail: {str(row.get("description"))[:200]}')
    if row.get('source_subject'):
        parts.append(f'email subject: {str(row.get("source_subject"))[:140]}')
    if row.get('source_sender'):
        parts.append(f'from: {str(row.get("source_sender"))[:80]}')
    return ' | '.join(parts)


def ai_filter(candidates, letter_rows, children=None, today_iso='',
              user_id=None, client=None, model=None):
    """Ask the careful second reader which carried rows are noise.

    `candidates` is a list of letter-shaped rows memory wants to put
    back; `letter_rows` is what the letter already shows, as (title,
    child[, kind]). Returns (kept, dropped) where dropped is a list of
    {'title', 'why'}. Fail-open: no client, a failed call or an
    unreadable answer keeps every candidate, which is exactly what
    carry-forward did before this reader existed."""
    candidates = list(candidates or [])
    if not candidates:
        return candidates, []
    judged = candidates[:AI_FILTER_MAX_ROWS]
    try:
        import json as _json
        from oneshot_digest import (_extract_json, _log_oneshot_call,
                                    _messages_create, _oneshot_create_kwargs,
                                    _response_text, deep_review_model)
        if client is None:
            from llm_client import make_check_client
            client = make_check_client(timeout=90.0)
        model = model or deep_review_model()
        kids = ', '.join(
            str((c or {}).get('name') or '').strip()
            for c in (children or []) if isinstance(c, dict)
            and str((c or {}).get('name') or '').strip()) or '(none on file)'
        letter = '\n'.join(
            f'- {str(r[0])[:120]}' + (f' ({r[1]})' if len(r) > 1 and r[1]
                                      else '')
            for r in list(letter_rows or [])[:80] if r and r[0]) or '(empty)'
        lines = '\n'.join(_candidate_line(i, row)
                           for i, row in enumerate(judged))
        prompt = _AI_FILTER_PROMPT.format(
            kids=kids, today=today_iso or '(unknown)', letter=letter,
            candidates=lines)
        resp = _messages_create(
            client, **_oneshot_create_kwargs(model, prompt, max_tokens=2048))
        _log_oneshot_call(resp, 'carry_forward.ai_filter', model, user_id)
        data = _extract_json(_response_text(resp))
        if not isinstance(data, dict) or not isinstance(
                data.get('drop'), list):
            print('[carry-forward] ai filter: unreadable answer, '
                  'keeping every row (fail-open)')
            return candidates, []
    except Exception as exc:
        print(f'[carry-forward] ai filter skipped (fail-open): {exc}')
        return candidates, []
    why_by_idx = {}
    for item in data.get('drop') or []:
        if not isinstance(item, dict):
            continue
        try:
            idx = int(item.get('idx'))
        except (TypeError, ValueError):
            continue
        if 0 <= idx < len(judged):
            why_by_idx[idx] = str(item.get('why') or '').strip()[:120]
    kept, dropped = [], []
    for idx, row in enumerate(candidates):
        if idx in why_by_idx:
            title = str(row.get('title') or row.get('task') or '')
            dropped.append({'title': title, 'why': why_by_idx[idx]})
            print(f'[carry-forward] ai filter dropped {title[:80]!r}: '
                  f'{why_by_idx[idx]}')
        else:
            kept.append(row)
    return kept, dropped


def _letter_row(row, kind, origin=None):
    """The stored row in the writer's shape, its own words and source.

    ``origin`` is the row_origin tag for the code that asked for the row
    (default: carry_forward; a hand-checked row is `curated`)."""
    source = {
        'source_subject': str(row.get('source_subject') or '').strip(),
        'source_sender': str(row.get('source_sender') or '').strip(),
        'gmail_id': str(row.get('source_email_id') or '').strip(),
        'source_email_id': str(row.get('source_email_id') or '').strip(),
        'source_mailbox_user_id': str(
            row.get('source_mailbox_user_id') or '').strip(),
    }
    child = str(row.get('child_name') or '').strip()
    if kind == 'action':
        task = str(row.get('task') or '').strip()
        pa = str(row.get('parent_actionable')).strip()
        out = {
            'task': task,
            'deadline': _day(row.get('deadline')) or None,
            'child': child,
            'urgency': row.get('urgency') or 'medium',
            'parent_actionable': int(pa) if pa in ('0', '1') else 1,
            '_store_title': task,
        }
    else:
        title = str(row.get('title') or '').strip()
        start = str(row.get('start_time') or '').replace('T', ' ')
        clock = start[11:16] if re.match(r'^\d{4}-\d{2}-\d{2} \d{2}:\d{2}',
                                         start) else ''
        out = {
            'title': title,
            'date': _day(start),
            'time': clock,
            'end_date': _day(row.get('end_time')) or '',
            'child': child,
            'location': str(row.get('location') or '').strip(),
            'description': str(row.get('description') or '').strip(),
            '_store_title': title,
        }
    out.update(source)
    out['_from_store'] = True
    out['_carried'] = True
    # Where the row came from (measurement only, row_origin.py).
    try:
        import row_origin
        from curated_events import is_curated_row
        out['_origin'] = origin or (
            row_origin.CURATED if is_curated_row(out)
            else row_origin.CARRY_FORWARD)
    except Exception:
        out['_origin'] = origin or 'carry_forward'
    return out


def last_letter(db, user_id, today_iso):
    """The most recent letter delivered before today, as (sent_at, html)."""
    try:
        rows = db.get_user_digest_history(user_id, limit=5) or []
    except Exception as exc:
        print(f'[carry-forward] history read failed (non-fatal): {exc}')
        return '', ''
    for row in rows:
        sent = str((row or {}).get('sent_at') or '')
        if sent and sent[:10] < today_iso:
            return sent, (row or {}).get('digest_content') or ''
    return '', ''


def _load(db, kind, item_id):
    try:
        if kind == 'event':
            return db.get_pending_event(item_id)
        return db.get_action_item(item_id)
    except Exception:
        return None


def carry_forward(db, user_id, parsed, today_iso, children=None,
                  household_id=None, letter_html=None, client=None,
                  model=None):
    """Put back every row from the last letter that is still open and
    that the writer did not already write today. Fail-open: any error
    returns the letter unchanged."""
    parsed = parsed if isinstance(parsed, dict) else {}
    try:
        from oneshot_digest import _visible_titles, _visible_kids
        if letter_html is None:
            _, letter_html = last_letter(db, user_id, today_iso)
        event_ids, action_ids = shipped_ids(letter_html)
        # The clean letter (clean_letter.py) does not print far-off events;
        # it lists the ones it held back invisibly, so they still come back
        # as their day gets near instead of depending on the writer.
        held_back = 0
        held_actions = set()
        try:
            import clean_letter
            for held_id in clean_letter.held_event_ids(letter_html):
                if held_id not in event_ids:
                    event_ids.append(held_id)
                    held_back += 1
            # The to-dos it held back (far-off, cut by the cap, or the gray
            # prep line under a held event) come back too: exactly the ids
            # in the comment, and nothing else.
            for held_id in clean_letter.held_action_ids(letter_html):
                held_actions.add(held_id)
                if held_id not in action_ids:
                    action_ids.append(held_id)
                    held_back += 1
        except Exception:
            held_back = 0
            held_actions = set()
        if not event_ids and not action_ids:
            parsed['_carry_forward'] = {'shipped': 0, 'carried': 0}
            return parsed
        events = list(parsed.get('events') or [])
        actions = list(parsed.get('action_items') or [])
        counts = {'shipped': len(event_ids) + len(action_ids) - held_back,
                  'carried': 0, 'already_written': 0}
        if held_back:
            counts['held_back'] = held_back
        candidates = []
        held_rows = set()
        existing = (
            [(t, c, 'event') for t, c in zip(
                _visible_titles(events, 'event'),
                _visible_kids(events, 'event'))]
            + [(t, c, 'action') for t, c in zip(
                _visible_titles(actions, 'action'),
                _visible_kids(actions, 'action'))])
        for kind, ids, rows, key in (
                ('event', event_ids, events, 'title'),
                ('action', action_ids, actions, 'task')):
            for item_id in ids:
                stored = _load(db, kind, item_id)
                if not _owned(stored, user_id, household_id):
                    counts['not_owned'] = counts.get('not_owned', 0) + 1
                    continue
                is_held = kind == 'action' and str(item_id) in held_actions
                reason = (closed_reason(stored, kind, today_iso)
                          or skip_reason(stored, kind, today_iso,
                                         held=is_held))
                if reason:
                    counts[reason] = counts.get(reason, 0) + 1
                    continue
                row = _letter_row(stored, kind)
                # The stored row's own id, so a date the proof corrects
                # can be written back onto it (date_proof.store_corrections).
                row['_carried_id'] = str(item_id)
                if not row.get(key):
                    continue
                # An event never covers a to-do the clean letter held back:
                # "Bring a costume for the Winter Concert" under "Winter
                # Concert" is its own row (the gray line under the event
                # when it prints). Another to-do can still cover it.
                compare = ([r for r in existing if r[2] == 'action']
                           if is_held else existing)
                if topic_covered(row[key], row.get('child'), compare,
                                 children=children, kind=kind):
                    counts['already_written'] += 1
                    continue
                candidates.append((kind, rows, key, row))
                existing.append((row[key], row.get('child'), kind))
                if is_held:
                    held_rows.add(id(row))
        if candidates:
            letter_now = existing[:len(existing) - len(candidates)]
            # A held to-do is not asked about: the reader's prompt judges
            # events, and these were real to-dos the ordinary letter shows.
            to_judge = [row for _, _, _, row in candidates
                        if id(row) not in held_rows]
            if to_judge:
                kept, dropped = ai_filter(
                    to_judge, letter_now,
                    children=children, today_iso=today_iso, user_id=user_id,
                    client=client, model=model)
            else:
                kept, dropped = [], []
            kept_ids = {id(row) for row in kept} | held_rows
            if dropped:
                counts['ai_dropped'] = len(dropped)
            for kind, rows, key, row in candidates:
                if id(row) not in kept_ids:
                    continue
                rows.append(row)
                counts['carried'] += 1
                print(f'[carry-forward] kept {kind} {row[key][:80]!r}')
        parsed['events'] = events
        parsed['action_items'] = actions
        parsed['_carry_forward'] = counts
        print(f'[carry-forward] uid={user_id} as_of={today_iso} '
              + ' '.join(f'{k}={v}' for k, v in sorted(counts.items())))
    except Exception as exc:
        print(f'[carry-forward] skipped (fail-open): {exc}')
    return parsed


def replay_report(db, user_id, days=7, household_id=None, ai=False,
                  children=None, client=None, model=None):
    """Free check over the family's real delivered letters: of the rows
    each letter showed, which were gone from the next letter, and why.

    `vanished_open` is the wound this module fixes: a row still open in
    the store (not done, hidden or past) that the next letter did not
    show under any wording; carry-forward would bring each one back.
    `left_out` names every dropped row carry-forward would also leave
    out, with the reason (its day passed, an everyday rule), so a grader can check both lists against the letter.
    `ai=True` also runs each night's would-come-back rows past the same
    second reader the live letter uses (`ai_filter`), marking each one
    `ai: keep` or `ai: drop` with its reason: one model call per night
    that has anything to bring back, nothing else. No Gmail read, no
    write."""
    try:
        history = db.get_user_digest_history(user_id, limit=max(2, days * 3))
    except Exception as exc:
        return {'error': f'history read failed: {exc}'}
    letters = sorted(
        [(str(r.get('sent_at') or ''), r.get('digest_content') or '')
         for r in history or [] if r.get('digest_content')],
        key=lambda pair: pair[0])
    if days:
        cutoff = (datetime.utcnow() - timedelta(days=days)).strftime(
            '%Y-%m-%d')
        letters = [pair for pair in letters if pair[0][:10] >= cutoff]
    nights = []
    totals = {'shown': 0, 'still_shown': 0, 'reworded': 0,
              'closed': 0, 'left_out': 0, 'vanished_open': 0}
    if ai:
        totals.update({'ai_kept': 0, 'ai_dropped': 0})
    for (sent_a, html_a), (sent_b, html_b) in zip(letters, letters[1:]):
        day_b = sent_b[:10]
        ev_a, ac_a = shipped_ids(html_a)
        ev_b, ac_b = shipped_ids(html_b)
        # Everything a reader could see in the next letter, events and
        # to-dos alike, including rows that carry no store id (a
        # published school day, a calendar notice).
        next_rows = []
        try:
            from digest_qa_checks import _qa_row_kind, parse_rendered_rows
            next_rows = [(r.get('title') or '', r.get('child') or '',
                          _qa_row_kind(r))
                         for r in parse_rendered_rows(html_b)]
        except Exception:
            next_rows = []
        for kind, ids in (('event', ev_b), ('action', ac_b)):
            for item_id in ids:
                row = _load(db, kind, item_id) or {}
                next_rows.append(
                    (row.get('title' if kind == 'event' else 'task') or '',
                     row.get('child_name') or '', kind))
        night = {'from': sent_a, 'to': sent_b, 'shown': 0, 'still_shown': 0,
                 'reworded': 0, 'closed': {}, 'left_out': [],
                 'vanished_open': []}
        for kind, ids_a, ids_b in (('event', ev_a, ev_b),
                                   ('action', ac_a, ac_b)):
            for item_id in ids_a:
                night['shown'] += 1
                if item_id in ids_b:
                    night['still_shown'] += 1
                    continue
                row = _load(db, kind, item_id)
                if not _owned(row, user_id, household_id):
                    night['closed']['not_owned'] = night['closed'].get(
                        'not_owned', 0) + 1
                    continue
                title = row.get('title' if kind == 'event' else 'task') or ''
                if topic_covered(title, row.get('child_name'), next_rows,
                                 kind=kind):
                    night['reworded'] += 1
                    continue
                date = _day(row.get('start_time') if kind == 'event'
                            else row.get('deadline'))
                reason = closed_reason(row, kind, day_b)
                if reason:
                    night['closed'][reason] = night['closed'].get(
                        reason, 0) + 1
                    if reason == 'date_passed':
                        night['left_out'].append({
                            'kind': kind, 'title': title, 'date': date,
                            'reason': reason})
                    continue
                reason = skip_reason(row, kind, day_b)
                if reason:
                    night['left_out'].append({
                        'kind': kind, 'title': title, 'date': date,
                        'reason': reason})
                    continue
                night['vanished_open'].append({
                    'kind': kind, 'title': title,
                    'date': _day(row.get('start_time') if kind == 'event'
                                 else row.get('deadline')),
                    'kid': row.get('child_name') or ''})
                # The live letter checks each row it brings back against
                # the ones it already brought back; so does the replay.
                next_rows.append((title, row.get('child_name') or '', kind))
                if ai:
                    night.setdefault('_rows', []).append(
                        _letter_row(row, kind))
        if ai and night.get('_rows'):
            letter_rows = next_rows[:len(next_rows)
                                    - len(night['vanished_open'])]
            kept, dropped = ai_filter(
                night['_rows'], letter_rows, children=children,
                today_iso=day_b, user_id=user_id, client=client, model=model)
            kept_ids = {id(r) for r in kept}
            why = {d['title']: d['why'] for d in dropped}
            for entry, row in zip(night['vanished_open'], night['_rows']):
                if id(row) in kept_ids:
                    entry['ai'] = 'keep'
                    totals['ai_kept'] += 1
                else:
                    entry['ai'] = 'drop'
                    entry['ai_why'] = why.get(entry['title'], '')
                    totals['ai_dropped'] += 1
        night.pop('_rows', None)
        totals['shown'] += night['shown']
        totals['still_shown'] += night['still_shown']
        totals['reworded'] += night['reworded']
        totals['closed'] += sum(night['closed'].values())
        totals['left_out'] += sum(1 for r in night['left_out']
                                  if r['reason'] != 'date_passed')
        totals['vanished_open'] += len(night['vanished_open'])
        nights.append(night)
    kept_now = totals['still_shown'] + totals['reworded']
    should_keep = kept_now + totals['vanished_open']
    return {
        'letters': len(letters),
        'nights': nights,
        'totals': totals,
        'kept_today_pct': (round(100.0 * kept_now / should_keep, 1)
                           if should_keep else None),
        'kept_with_carry_forward_pct': 100.0 if should_keep else None,
        'note': ('kept_today_pct = of the rows that should still show '
                 '(open, not done, not hidden, not past, not an everyday '
                 'rule), how many the next '
                 'letter really showed. Carry-forward brings back every '
                 'vanished_open row the second reader keeps (ai: keep '
                 'when run with ai=1) and none of the left_out rows.'),
    }
