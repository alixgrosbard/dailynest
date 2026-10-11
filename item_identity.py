"""One permanent ID per item (2026-10-10).

The repeat problem, measured on delivered Resend HTML from Oct 6 to 9: every
repeat in a letter was two different STORED rows for one real-world item.
The page never printed one stored row twice. Two things make the extra row:

  * a later mention (a reminder email, a reworded copy, our own rewrite of a
    saved row) is stored as a new row whenever its words do not match the
    old row exactly (digest_control_rows.persist_control_row reuses a row
    only on exact identity); and
  * when a letter does work out that two rows are one item (the exact
    fold, the same-source fold, the AI repeat-spotter), that decision lives
    for one run. Both stored rows stay open, tomorrow's Remember block
    offers both again, and the letter has to catch the repeat all over.

This module makes the decision stick. When a letter PROVES two stored rows
are the same item, the extra row (the alias) is linked to the row that
stays (the canonical), and the alias is stored hidden, reason
``same_item``, with an Undo in the letter's Hidden footer. Every surface
that reads open stored rows (Remember, carry-forward, the dashboard, SMS)
already skips hidden rows, so the item is one row everywhere from then on.
A later letter that brings the alias's words back (the old email is still
in the window) prints ONE row: rows whose stored ids resolve to the same
canonical print once.

Proof only. A link is written for:
  * ``exact``        -- the exact-title fold: same words, day, audience, clock;
  * ``same_source``  -- the same-fact fold of two rows citing ONE email;
  * ``retitled``     -- our own rewrite of a saved row under a fuller title;
  * ``judged_same``  -- the AI repeat-spotter's verdict with a verified quote;
  * ``calendar_copy``-- a writer row whose cited source IS a published
                        school-calendar entry on the same day.
A fold made on similar words alone, across two emails, is never linked: it
is logged as ``word_fold`` and stays a render-time fold. When unsure, two
rows stay two rows; a repeat is cheaper than a lost item.

Switch: ITEM_IDENTITY_ENABLED, three states, read at call time (Render's
env-var cap is full, so the pilot default lives here):
  * unset  = the pilot accounts only (founder first);
  * ``1``  = every family;
  * ``0``  = nobody.
Families the switch does not cover get a shadow log line
(``[item-identity] shadow would_link ...``) and nothing else changes.
SUNSET: retire the switch after two clean founder weeks graded off
delivered Resend HTML with no real item tucked away, widen to the fleet,
then delete the switch once the word-matching folds have been shown to be
a safety net only.
"""

import os
import re

_ON_VALUES = ('1', 'true', 'yes', 'on')
_OFF_VALUES = ('0', 'false', 'no', 'off')

# Founder first; widen after her delivered letters are graded clean.
PILOT_ACCOUNTS = frozenset({'alixgrosbard@gmail.com'})

# Reasons that may act. Everything else is logged and left alone.
STRONG_REASONS = ('exact', 'same_source', 'retitled', 'judged_same',
                  'calendar_copy')
HIDE_REASON = 'same_item'
MAX_CHAIN = 8


def scope() -> str:
    """READ-ONLY for /admin/flags: 'off', 'pilot' or 'fleet'. One parser
    for the page and the gate, so they cannot drift. An unknown raw value
    stays 'pilot' and is never echoed. SUNSET: see the module docstring."""
    raw = (os.environ.get('ITEM_IDENTITY_ENABLED') or '').strip().lower()
    if raw in _OFF_VALUES:
        return 'off'
    if raw in _ON_VALUES:
        return 'fleet'
    return 'pilot'


def _pilot_user(db, user_id) -> bool:
    if not user_id or not PILOT_ACCOUNTS:
        return False
    try:
        user = (db.get_user(user_id) if db is not None
                and hasattr(db, 'get_user') else None)
        if user is None:
            from database import Database
            user = Database().get_user(user_id)
        return (user or {}).get('email', '').strip().lower() in PILOT_ACCOUNTS
    except Exception:  # noqa: BLE001
        return False


def enabled(db, user_id) -> bool:
    """Whether this family's letters may write links and tuck rows away.
    Fails closed on an unreadable account."""
    mode = scope()
    if mode == 'fleet':
        return True
    if mode == 'off':
        return False
    return _pilot_user(db, user_id)


# ---------------------------------------------------------------------------
# Reading links
# ---------------------------------------------------------------------------

def link_map(db, user_id) -> dict:
    """{(kind, alias_id): canonical_id} for the family's active links.
    Fail-open to no links."""
    try:
        rows = db.get_item_identity_links(user_id) or []
    except Exception as exc:  # noqa: BLE001
        print(f'[item-identity] link read failed (non-fatal): {exc}')
        return {}
    out = {}
    for r in rows:
        kind, alias, canon = r.get('kind'), r.get('alias_id'), r.get('canonical_id')
        if kind in ('event', 'action') and alias and canon and alias != canon:
            out[(kind, str(alias))] = str(canon)
    return out


def canonical(mapping, kind, item_id):
    """The id an item resolves to: follow alias -> canonical links to the
    end. Cycle-safe; an unknown id is its own canonical."""
    cur = str(item_id or '')
    if not cur:
        return cur
    seen = {cur}
    for _ in range(MAX_CHAIN):
        nxt = mapping.get((kind, cur))
        if not nxt or nxt in seen:
            break
        seen.add(nxt)
        cur = nxt
    return cur


# ---------------------------------------------------------------------------
# Finding proof in today's letter
# ---------------------------------------------------------------------------

_ID_KEYS = {'event': ('event_id', '_carried_id'),
            'action': ('_action_id', '_carried_id')}
_LISTS = (('event', 'events', 'title', 'date'),
          ('action', 'action_items', 'task', 'deadline'))


def _row_id(row, kind):
    for key in _ID_KEYS[kind]:
        if row.get(key):
            return str(row[key])
    return ''


def _survivor_by_key(parsed, key):
    """(kind, row) carrying fold key ``key``, or (None, None)."""
    if not key:
        return None, None
    for kind, list_key, _t, _d in _LISTS:
        for row in parsed.get(list_key) or []:
            if isinstance(row, dict) and row.get('_fold_key') == key:
                return kind, row
    return None, None


def _title(row, kind):
    return str(row.get('title' if kind == 'event' else 'task') or '').strip()


def _norm(text):
    return ' '.join(str(text or '').casefold().split())


_TITLE_STOP = frozenset({'the', 'and', 'for', 'day', 'school', 'schools', 'no'})


def _title_words(text):
    return {w for w in re.findall(r"[a-z0-9]+", _norm(text))
            if len(w) >= 3 and w not in _TITLE_STOP}


def _same_calendar_title(title, ctitle, school):
    """The writer's own title says the calendar entry's title: equal, or,
    with this school's name taken off the front, every word of it is in
    the entry's title ("Northwestern Middle School: Holiday" for
    "Holiday - schools closed"). A different thing ("Return medication
    form") never is."""
    if not title or not ctitle:
        return False
    if _norm(title) == _norm(ctitle):
        return True
    t = _norm(title)
    sch = _norm(school)
    if sch and t.startswith(sch):
        t = t[len(sch):].lstrip(' :-\u2013\u2014')
    words = _title_words(t)
    return bool(words) and words <= _title_words(ctitle)


def _span(row):
    start = str(row.get('date') or '')[:10]
    end = str(row.get('end_date') or row.get('end_time') or '')[:10]
    return start, (end if end > start else start)


def _kids(row):
    raw = str(row.get('child') or '')
    names = {n.strip().casefold() for n in raw.replace('&', ',').split(',')}
    return {n for n in names if n and n not in ('family', 'unknown', 'both', 'everyone')}


def _kids_agree(a, b):
    ka, kb = _kids(a), _kids(b)
    return not (ka and kb and ka.isdisjoint(kb))


def calendar_copy_pairs(parsed):
    """(writer_row, calendar_row) pairs: an event printed in the same
    letter as a published school-calendar entry, on the same days, that is
    provably a copy of it. Proof is that the writer cited the calendar
    entry itself, never matching words:
      * the row's cited source subject IS the label the Remember block
        shows for that entry, school name included ("Holiday - schools
        closed (Northwestern Middle School)"), AND the row's own title says
        that entry's title (equal, or its words all inside it once this
        school's name is taken off the front). A citation alone is not proof: a medication
        form whose cited subject happens to be a closure label on the same
        day is a different item (Codex re-review, 2026-10-11).
    The same calendar link is NOT proof: one published page can list
    several schools' days (Codex review, 2026-10-10). The same title alone is NOT proof: two schools close for the same
    district break under the same words, and the school's own email
    rarely carries a place (review, 2026-10-10). A curated row is never a
    copy."""
    events = [r for r in parsed.get('events') or [] if isinstance(r, dict)]
    calendar = []
    for row in events:
        if row.get('_check_hidden'):
            continue
        if (row.get('_school_calendar') or row.get('school_calendar_key')
                or str(row.get('source') or '') == 'school_calendar'):
            title = _title(row, 'event')
            school = str(row.get('location') or row.get('school_name') or '').strip()
            labels = {_norm(f'{title} ({school})')} if school else set()
            if _span(row)[0] and title:
                calendar.append((_span(row), labels, title, school, row))
    if not calendar:
        return []
    pairs = []
    for row in events:
        if (row.get('_check_hidden') or row.get('_school_calendar')
                or row.get('school_calendar_key')
                or str(row.get('source') or '') == 'school_calendar'
                or str(row.get('source_sender') or '').strip().lower()
                == 'admin manual add'):
            continue
        span = _span(row)
        if not span[0]:
            continue
        subject = _norm(row.get('source_subject'))
        hits = []
        title = _title(row, 'event')
        for cspan, labels, ctitle, school, cal in calendar:
            if cspan != span or cal is row:
                continue
            if not (subject and subject in labels):
                continue
            if not _same_calendar_title(title, ctitle, school):
                continue                 # cites the entry but is another item
            if not _kids_agree(row, cal):
                continue                 # two kids' days off stay two
            hits.append(cal)
        if len(hits) == 1:
            pairs.append((row, hits[0]))
    return pairs


def proposed_links(parsed):
    """Every (kind, alias_id, canonical_id, reason, alias_title,
    canonical_title) today's letter can prove, strong and weak alike.
    Pure: reads ``parsed`` only."""
    out = []
    seen = set()

    def add(kind, alias, canon, reason, at, ct):
        alias, canon = str(alias or ''), str(canon or '')
        if not alias or not canon or alias == canon:
            return
        if (kind, alias) in seen:
            return
        seen.add((kind, alias))
        out.append((kind, alias, canon, reason, at, ct))

    # 1. Folded stored twins noted by the folds themselves.
    for note in parsed.get('_folded_store_twins') or []:
        if not isinstance(note, dict):
            continue
        kind = note.get('kind')
        if kind not in ('event', 'action'):
            continue
        why = str(note.get('why') or '')
        reason = {'exact': 'exact', 'retitled': 'retitled',
                  'judged_same': 'judged_same'}.get(why)
        if why == 'paraphrase':
            reason = 'same_source' if note.get('same_source') else 'word_fold'
        if not reason:
            reason = 'word_fold' if why else 'unknown_fold'
        skind, survivor = _survivor_by_key(parsed, note.get('survivor_key'))
        if survivor is None or skind != kind:
            continue
        canon = _row_id(survivor, kind)
        if note.get('require_persisted'):
            # Our own rewrite: the old id must have been stored again under
            # a fresh id, never pointed at itself.
            canon = str(survivor.get(_ID_KEYS[kind][0]) or '')
        add(kind, note.get('id'), canon, reason,
            str(note.get('title') or ''), _title(survivor, kind))

    # 2. Twins the AI repeat-spotter folded (they stay in the list, hidden).
    for kind, list_key, _t, _d in _LISTS:
        for row in parsed.get(list_key) or []:
            if (not isinstance(row, dict) or row.get('_check_cls') != 'duplicate_fold'
                    or not row.get('_check_hidden')):
                continue
            skind, survivor = _survivor_by_key(parsed, row.get('_folded_into_key'))
            if survivor is None or skind != kind:
                continue
            add(kind, row.get(_ID_KEYS[kind][0]), _row_id(survivor, kind),
                'judged_same', _title(row, kind), _title(survivor, kind))

    # 3. A writer row that copies a published calendar entry.
    for writer_row, cal_row in calendar_copy_pairs(parsed):
        add('event', writer_row.get('event_id'), cal_row.get('event_id'),
            'calendar_copy', _title(writer_row, 'event'),
            _title(cal_row, 'event'))
    return out


def _drop_calendar_copy(parsed, alias):
    """Today's letter: the writer's copy of a published calendar entry
    folds into the calendar row (which takes what only the copy said)."""
    for writer_row, cal_row in calendar_copy_pairs(parsed):
        if str(writer_row.get('event_id') or '') != alias:
            continue
        _merge(cal_row, writer_row, 'event')
        parsed['events'] = [r for r in parsed.get('events') or []
                            if r is not writer_row]
        return True
    return False


# ---------------------------------------------------------------------------
# Acting
# ---------------------------------------------------------------------------

def _merge(survivor, twin, kind):
    try:
        from same_fact_judge import _merge as merge
        merge(survivor, twin, kind)
    except Exception as exc:  # noqa: BLE001
        print(f'[item-identity] merge skipped (non-fatal): {exc}')


def _stored_row(db, kind, item_id):
    try:
        if kind == 'event':
            return db.get_pending_event(item_id)
        return db.get_action_item(item_id)
    except Exception:  # noqa: BLE001
        return None


def _is_curated_stored(row):
    return str((row or {}).get('source_sender') or '').strip().lower() == 'admin manual add'


def _printing_ids(parsed, kind, skip_calendar_copy=False):
    """The stored id each printing row answers to.
    A writer's calendar copy about to fold into its calendar row does not
    count as printing."""
    copies = ({id(w) for w, _c in calendar_copy_pairs(parsed)}
              if skip_calendar_copy else set())
    ids = set()
    for k, list_key, _t, _d in _LISTS:
        if k != kind:
            continue
        for row in parsed.get(list_key) or []:
            if (isinstance(row, dict) and not row.get('_check_hidden')
                    and id(row) not in copies):
                # Its own stored id, or only the carried one when saving
                # it again failed (the row still prints under that id).
                rid = row.get(_ID_KEYS[kind][0]) or row.get('_carried_id')
                if rid:
                    ids.add(str(rid))
    return ids


def record_links(db, user_id, parsed, act):
    """Write today's proven links. ``act`` False = log only. Returns the
    list of links written (or that would be written)."""
    written = []
    undone = set()
    if act:
        try:
            # A parent's Undo means "these are two things", whichever way
            # round tomorrow's fold happens to see the pair.
            undone = {(r.get('kind'),
                       frozenset((str(r.get('alias_id')), str(r.get('canonical_id')))))
                      for r in db.get_item_identity_links(user_id, include_undone=True) or []
                      if r.get('undone_at')}
        except Exception as exc:  # noqa: BLE001
            print(f'[item-identity] undone read failed; acting on nothing: {exc}')
            return written
    for kind, alias, canon, reason, at, ct in proposed_links(parsed):
        if reason not in STRONG_REASONS:
            print(f'[item-identity] skipped_weak kind={kind} reason={reason} '
                  f'alias={alias} canonical={canon} {at[:60]!r} -> {ct[:60]!r}')
            continue
        if not act:
            print(f'[item-identity] shadow would_link kind={kind} '
                  f'reason={reason} alias={alias} canonical={canon} '
                  f'{at[:60]!r} -> {ct[:60]!r}')
            written.append((kind, alias, canon, reason))
            continue
        if (kind, frozenset((alias, canon))) in undone:
            continue                     # a parent took this copy back
        if alias in _printing_ids(parsed, kind, skip_calendar_copy=(reason == 'calendar_copy')):
            # The store handed the alias's id to a row that still prints:
            # tucking it away would hide a printing row tomorrow.
            continue
        stored_alias = _stored_row(db, kind, alias)
        stored_canon = _stored_row(db, kind, canon)
        if not stored_alias or not stored_canon:
            continue
        if (str(stored_alias.get('user_id') or '') != str(user_id)
                or str(stored_canon.get('user_id') or '') != str(user_id)):
            continue
        if _is_curated_stored(stored_alias) or stored_alias.get('school_calendar_key'):
            continue                     # hand-checked and published rows stay
        mapping = link_map(db, user_id)
        if canonical(mapping, kind, canon) == alias:
            continue                     # would close a loop
        try:
            new = db.add_item_identity_link(
                user_id, kind, alias, canon, reason, f'{at[:200]} -> {ct[:200]}')
        except Exception as exc:  # noqa: BLE001
            print(f'[item-identity] link write failed (non-fatal): {exc}')
            continue
        if reason == 'calendar_copy' and not _drop_calendar_copy(parsed, alias):
            continue                     # the copy still prints: never hide it
        if not new:
            continue                     # already linked, or undone by a parent
        hidden = False
        if not stored_alias.get('hidden_at'):
            fn = getattr(db, 'mark_event_hidden' if kind == 'event'
                         else 'mark_action_hidden', None)
            try:
                hidden = bool(fn and fn(user_id, alias, HIDE_REASON))
            except Exception as exc:  # noqa: BLE001
                print(f'[item-identity] hide failed (non-fatal): {exc}')
        if hidden:
            parsed.setdefault('_one_brain_hidden', []).append({
                'kind': kind, 'title': at or _title(stored_alias, kind),
                'reason': f'same as: {ct[:60]}', 'id': alias})
        print(f'[item-identity] linked kind={kind} reason={reason} '
              f'alias={alias} canonical={canon} hidden={int(hidden)} '
              f'{at[:60]!r} -> {ct[:60]!r}')
        written.append((kind, alias, canon, reason))
    return written


def one_id_one_row(parsed, mapping):
    """Rows whose stored ids resolve to the same canonical print once.
    The survivor is the row that IS the canonical, else the first one;
    it takes what only the others said. Returns the number dropped."""
    dropped = 0
    for kind, list_key, _t, _d in _LISTS:
        rows = parsed.get(list_key) or []
        groups = {}
        for row in rows:
            if not isinstance(row, dict) or row.get('_check_hidden'):
                continue
            rid = row.get(_ID_KEYS[kind][0])
            if not rid:
                continue
            groups.setdefault(canonical(mapping, kind, rid), []).append(row)
        drop = []
        for canon, members in groups.items():
            if len(members) < 2:
                continue
            survivor = next((r for r in members
                             if str(r.get(_ID_KEYS[kind][0])) == canon),
                            members[0])
            for row in members:
                if row is survivor:
                    continue
                _merge(survivor, row, kind)
                drop.append(row)
                print(f'[item-identity] one id, one row ({kind} {canon}): '
                      f'dropped {_title(row, kind)[:80]!r}, kept '
                      f'{_title(survivor, kind)[:80]!r}')
        if drop:
            parsed[list_key] = [r for r in rows if not any(r is d for d in drop)]
            dropped += len(drop)
    return dropped


def after_persist(db, user_id, parsed):
    """Run once per live letter, after every row has its stored id.
    Pilot families: write proven links, tuck aliases away, print by id.
    Everyone else: log what it would link. Fail-open."""
    try:
        act = enabled(db, user_id)
        written = record_links(db, user_id, parsed, act)
        if not act:
            if written:
                print(f'[item-identity] shadow uid={user_id} '
                      f'would_link={len(written)}')
            return parsed
        dropped = one_id_one_row(parsed, link_map(db, user_id))
        print(f'[item-identity] uid={user_id} linked={len(written)} '
              f'one_id_dropped={dropped}')
    except Exception as exc:  # noqa: BLE001
        print(f'[item-identity] skipped (non-fatal): {exc}')
    return parsed


def undo(db, user_id, kind, item_id):
    """A parent took a tucked-away copy back (Hidden footer Undo). The link
    is undone and never written again. Fail-open."""
    try:
        n = db.undo_item_identity_links(user_id, kind, item_id)
        if n:
            print(f'[item-identity] undone kind={kind} alias={item_id} links={n}')
        return n
    except Exception as exc:  # noqa: BLE001
        print(f'[item-identity] undo failed (non-fatal): {exc}')
        return 0
