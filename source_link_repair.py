"""Make "See email" open the email the row's facts actually came from.

PR #278 (`SOURCE_LINK_PROOF`) stopped NEW rows getting a guessed link.
It never touched the ids already sitting in `pending_events` /
`action_items`, and conserve copies a stored row forward every morning
without re-checking it, so a wrong id minted before that fix ships
forever. Graded off lcfreeman's delivered Resend HTML on 2026-09-01:
30 See email buttons, 16 distinct messages, and one Wildwood
after-school-enrichment email still serving three unrelated rows — the
library books, the Junior Mystery Adventures class, and Maddie's
birthday party. That is her original report, unchanged.

The repair is possible because the pre-fix code was fill-only on the
SUBJECT and overwrite-on-placeholder for the ID:

    if subj and not (item.get('source_subject') or '').strip():
        item['source_subject'] = subj

So on a broken row the stored `source_subject` is still the model's own
claim about where the facts came from, and only `source_email_id` was
replaced by whatever the index landed on. The two disagree, and that
disagreement is checkable against Gmail without any judgement call.

Three outcomes, in order of preference:

  relink   the stored subject names exactly ONE message in her mailbox
           -> point the button at that message. The link now opens the
           email with the information, which is the whole ask.

  unlink   nothing unique matches -> drop the id and KEEP the subject.
           `digest_sender._v2_source_url` then renders a Gmail search
           for that subject, which lands her in the right conversation
           instead of opening a stranger's mail. A button that searches
           is worse than a correct link and far better than a wrong one.

  keep     stored subject and real subject agree. Nothing to do.

A row carrying an id but NO claimed subject is REPORTED and never
touched: there is nothing to check it against, and clearing it would
delete the button outright (`_v2_source_url` returns '' with neither
field), turning a maybe-wrong link into no link at all.

This module is pure logic — Gmail I/O is injected — so the decisions
are testable without a mailbox. Bounds live here because the caller
runs on the one web worker that writes every morning's letters (the
2026-08-26 outage): a cap on distinct messages read, a cap on searches,
one user at a time, and never a thread fan-out.
"""

# Bounds. Deliberately small: this is an on-demand repair drawer, not a
# job that should ever be racing the send wave.
MAX_IDS_DEFAULT = 60
MAX_SEARCHES_DEFAULT = 40

VERDICT_KEEP = 'keep'
VERDICT_RELINK = 'relink'
VERDICT_UNLINK = 'unlink'
VERDICT_UNPROVABLE = 'unprovable'

# Verdicts that change a stored row.
ACTING_VERDICTS = (VERDICT_RELINK, VERDICT_UNLINK)


def normalize_subject(value):
    """Whitespace-collapsed, lowercased. Same shape the audit endpoint
    already compares with, so the report and the repair cannot disagree
    about what counts as the same subject."""
    return ' '.join((value or '').split()).lower()


def subjects_agree(claimed, real):
    """True when a row's claimed subject and a message's real subject
    describe the same mail.

    Substring either way on purpose: a stored subject is frequently the
    model's trimmed rendering of a long one ("Fwd: " prefixes, trailing
    " - Wildwood ASE"), and requiring equality would call every one of
    those a wrong link and unlink a button that works.
    """
    c = normalize_subject(claimed)
    r = normalize_subject(real)
    if not c or not r:
        return False
    return c == r or c in r or r in c


def _distinct_ids(rows):
    """Stored ids in first-seen order, so a cap takes a stable prefix
    rather than an arbitrary set-ordering slice."""
    seen = []
    for row in rows or []:
        gid = ((row or {}).get('source_email_id') or '').strip()
        if gid and gid not in seen:
            seen.append(gid)
    return seen


def plan_repairs(rows, real_subject_for, find_by_subject,
                 max_ids=MAX_IDS_DEFAULT,
                 max_searches=MAX_SEARCHES_DEFAULT):
    """Decide what each stored row's See email link should point at.

    `rows`             dicts with kind ('event'|'action'), id,
                       source_email_id, source_subject, label.
    `real_subject_for` gmail_id -> (subject or None, readable: bool).
                       The caller caches; this asks once per id.
    `find_by_subject`  subject -> list of gmail_ids whose real subject
                       agrees with it. More than one is ambiguous and
                       must never be guessed between.

    Returns (actions, stats). Nothing is written here — the caller
    decides whether to execute, so a dry run is the same code path as
    the real one and cannot drift from it.
    """
    rows = [r for r in (rows or []) if isinstance(r, dict)]
    ids = _distinct_ids(rows)[:max_ids]
    in_scope = set(ids)

    subject_cache = {}

    def _real(gid):
        if gid not in subject_cache:
            try:
                subject_cache[gid] = real_subject_for(gid)
            except Exception as e:                       # noqa: BLE001
                # An unreadable id is itself a broken button; fall
                # through to the search arm rather than raising.
                print(f'[source-repair] could not read {gid}: {e}')
                subject_cache[gid] = (None, False)
        return subject_cache[gid]

    searches = {}

    def _search(subject):
        key = normalize_subject(subject)
        if key in searches:
            return searches[key]
        if len(searches) >= max_searches:
            return None                                  # budget spent
        try:
            hits = list(find_by_subject(subject) or [])
        except Exception as e:                           # noqa: BLE001
            print(f'[source-repair] search failed for {subject[:60]!r}: {e}')
            hits = []
        searches[key] = hits
        return hits

    actions = []
    stats = {'rows': len(rows), 'checked': 0, 'keep': 0, 'relink': 0,
             'unlink': 0, 'unprovable': 0, 'out_of_scope': 0,
             'ids_read': 0, 'searches': 0}

    for row in rows:
        gid = (row.get('source_email_id') or '').strip()
        if not gid:
            continue
        if gid not in in_scope:
            stats['out_of_scope'] += 1
            continue
        claimed = (row.get('source_subject') or '').strip()

        if not claimed:
            # Nothing to check the id against. Clearing it would leave
            # the row with neither id nor subject, and _v2_source_url
            # renders no button at all in that state — a worse outcome
            # than a link that might be right.
            stats['unprovable'] += 1
            actions.append({
                'kind': row.get('kind'), 'row_id': row.get('id'),
                'label': row.get('label'), 'verdict': VERDICT_UNPROVABLE,
                'from_id': gid, 'to_id': gid, 'claimed': '',
                'opens': None,
                'why': 'row stores no subject, so nothing can prove or '
                       'disprove this id',
            })
            continue

        real, readable = _real(gid)
        stats['checked'] += 1

        if readable and subjects_agree(claimed, real):
            stats['keep'] += 1
            actions.append({
                'kind': row.get('kind'), 'row_id': row.get('id'),
                'label': row.get('label'), 'verdict': VERDICT_KEEP,
                'from_id': gid, 'to_id': gid, 'claimed': claimed,
                'opens': real, 'why': 'stored subject is this message',
            })
            continue

        # Either the button opens a different email than the row claims,
        # or the id no longer reads at all. Both are broken links, and
        # both are repaired the same way: find the mail the row names.
        hits = _search(claimed)
        if hits is None:
            # Search budget spent — say so rather than unlinking on a
            # question we never actually asked.
            stats['unprovable'] += 1
            actions.append({
                'kind': row.get('kind'), 'row_id': row.get('id'),
                'label': row.get('label'), 'verdict': VERDICT_UNPROVABLE,
                'from_id': gid, 'to_id': gid, 'claimed': claimed,
                'opens': real,
                'why': 'search budget spent before this row was checked',
            })
            continue

        unique = [h for h in dict.fromkeys(hits) if h]
        if len(unique) == 1 and unique[0] != gid:
            stats['relink'] += 1
            actions.append({
                'kind': row.get('kind'), 'row_id': row.get('id'),
                'label': row.get('label'), 'verdict': VERDICT_RELINK,
                'from_id': gid, 'to_id': unique[0], 'claimed': claimed,
                'opens': real,
                'why': 'exactly one message in her mailbox has this subject',
            })
            continue

        if len(unique) == 1 and unique[0] == gid:
            # The id is right and the subjects merely read differently
            # (a forward, a trimmed rendering). Keep it — unlinking a
            # working button to satisfy a string comparison is the
            # wrong trade.
            stats['keep'] += 1
            actions.append({
                'kind': row.get('kind'), 'row_id': row.get('id'),
                'label': row.get('label'), 'verdict': VERDICT_KEEP,
                'from_id': gid, 'to_id': gid, 'claimed': claimed,
                'opens': real,
                'why': 'search resolved back to this same message',
            })
            continue

        stats['unlink'] += 1
        actions.append({
            'kind': row.get('kind'), 'row_id': row.get('id'),
            'label': row.get('label'), 'verdict': VERDICT_UNLINK,
            'from_id': gid, 'to_id': '', 'claimed': claimed,
            'opens': real,
            'why': ('no message has this subject' if not unique
                    else f'{len(unique)} messages share this subject; '
                         f'guessing between them is how this broke'),
        })

    stats['ids_read'] = len(subject_cache)
    stats['searches'] = len(searches)
    return actions, stats


def apply_repairs(db, user_id, actions, execute=False):
    """Write the acting verdicts. Dry run by default.

    A relink sets the proven id; an unlink clears it and leaves
    `source_subject` in place so the button degrades to a subject
    search. Nothing else on the row is touched, and a row is never
    deleted or hidden here.
    """
    applied = {'relink': 0, 'unlink': 0, 'failed': 0}
    if not execute:
        return applied
    for act in actions or []:
        verdict = act.get('verdict')
        if verdict not in ACTING_VERDICTS:
            continue
        try:
            ok = db.set_row_source_email_id(
                act.get('kind'), act.get('row_id'), act.get('to_id') or '',
                user_id=user_id)
        except Exception as e:                           # noqa: BLE001
            print(f"[source-repair] write failed for "
                  f"{act.get('kind')} {act.get('row_id')}: {e}")
            applied['failed'] += 1
            continue
        if ok:
            applied[verdict] += 1
        else:
            applied['failed'] += 1
    return applied


# --------------------------------------------------------------------
# The render-time half.
#
# The repair above cleans what is already stored. This stops a wrong id
# reaching TOMORROW'S letter while that cleanup is still pending, and it
# keeps working afterwards. It costs nothing: no Gmail call, no model
# call, decided entirely from rows already in hand — which matters
# because this runs on the one web worker that writes every morning's
# letters (the 2026-08-26 outage).
#
# The discriminator is free. Writer prompt rule 9: "source_subject is
# that email's subject line", copied verbatim. So four rows genuinely
# minted from one newsletter all carry the SAME subject string, while
# rows wrongly collapsed onto one id carry DIFFERENT ones — lcfreeman's
# three shared the Wildwood enrichment id while claiming the enrichment
# class, the library day, and Maddie's birthday party. One id cannot be
# the source of three different subjects, so at most one of those rows
# can be right, and the letter itself proves it.

def resolve_render_conflicts(parsed, emails=None):
    """Stop one email's id serving rows that name different emails.

    Within a group of rows sharing a stored `gmail_id`:

      * all claiming the SAME subject -> untouched. This is the ordinary
        newsletter fanning into several rows, and it is the common case;
        the guard must never cost it its links.

      * claiming DIFFERENT subjects -> the id can be right for at most
        one of them and the row's own words say which. When that message
        is in today's window we know its real subject, so the row that
        agrees KEEPS the id and the rest drop theirs. When it is not, no
        row can be verified and every row carrying its own subject drops.

    A dropped row keeps `source_subject`, so `_v2_source_url` renders a
    Gmail search for that subject and the button lands in the right
    conversation instead of opening a stranger's mail.

    A row in a conflicted group with NO subject of its own keeps the id
    and is logged: there is nothing to search on, so clearing it would
    render no button at all, which is a worse answer than a link that
    might be right.

    Mutates and returns `parsed`.
    """
    parsed = parsed or {}
    rows = [r for r in ((parsed.get('events') or [])
                        + (parsed.get('action_items') or []))
            if isinstance(r, dict)]

    real_subject = {}
    for em in (emails or []):
        if not isinstance(em, dict):
            continue
        gid = (em.get('gmail_id') or em.get('id') or '').strip()
        subj = (em.get('subject') or '').strip()
        if gid and subj:
            real_subject[gid] = subj

    groups = {}
    for row in rows:
        gid = (row.get('gmail_id') or '').strip()
        if gid:
            groups.setdefault(gid, []).append(row)

    dropped = conflicts = kept_blind = 0
    for gid, members in groups.items():
        claims = {normalize_subject(r.get('source_subject'))
                  for r in members if (r.get('source_subject') or '').strip()}
        real = real_subject.get(gid)
        # Two ways a group is wrong, and the second catches a row sitting
        # ALONE on an id: several rows naming different emails (one id
        # cannot be all of them), or any row naming an email that is not
        # the one this id actually is. The second needs today's window to
        # know the id's real subject; without it only the first applies.
        contradicted = bool(real) and any(
            not subjects_agree(r.get('source_subject'), real)
            for r in members if (r.get('source_subject') or '').strip())
        if len(claims) < 2 and not contradicted:
            continue                      # one newsletter, several rows
        conflicts += 1
        for row in members:
            claimed = (row.get('source_subject') or '').strip()
            if not claimed:
                # Nothing to fall back to; a wrong-ish link beats none.
                kept_blind += 1
                continue
            if real and subjects_agree(claimed, real):
                continue                  # the rightful owner, proven
            row['gmail_id'] = ''
            dropped += 1

    if conflicts:
        print(f'[source-link] render conflicts={conflicts} '
              f'links_dropped_to_subject_search={dropped} '
              f'kept_without_a_subject={kept_blind}')
    return parsed
