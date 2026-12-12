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

import re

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
# The 1.0 guarantee, restored as a check.
#
# 1.0 built a letter one email at a time and stamped gmail_id straight
# off the loop variable (claude_parser.py:7150, :7379). The link was a
# fact, not a decision, and a row could not be attached to the wrong
# email. 2.0 reads the window in one pass and asks the model which
# EMAIL number a row came from, so the link became an opinion -- and
# when the model names the wrong one, source_subject is stamped from
# that same wrong email, leaving the stored pair internally consistent
# and entirely wrong. That is why the 2026-09-01 audit of lcfreeman's
# account read 352 keep / 0 disagreements while her delivered letter
# still had a birthday party opening an after-school newsletter.
#
# Nothing about the stored pair can catch that. The row's own WORDS can:
# "Squishy Dumpling" is in the invitation and in no enrichment mail.
# So before a link ships, require the email to actually contain what the
# row says. Free -- the bodies are already in memory.
#
# Built report-only on the evening of 2026-09-01 and promoted to the
# acting gate the same night on the founder's call ("build it and deploy
# during a quiet period"). It only ever REMOVES a link it cannot justify
# -- the button degrades to a subject search -- so its worst false
# positive costs one click and its worst false negative is today's
# behaviour. SOURCE_LINK_CONTENT_GATE=0 restores the pre-gate letter
# byte for byte.

_STOPWORDS = frozenset("""
a an and are as at be by for from has have if in into is it its of on or
that the this to was were will with your you our we all any can may not
about when them then than there here through especially already nothing
some more most other each both also just only very even back
""".split())

# Words true of half a kid digest, so they prove nothing about WHICH
# email a row came from.
_GENERIC = frozenset("""
school class classes program programs meeting event events day days week
weeks first last begins begin start starts end ends register registration
sign signup form forms complete submit return send email please parent
parents family families child children kid kids student students fall
spring summer winter morning afternoon evening night today tomorrow
monday tuesday wednesday thursday friday saturday sunday info information
new open closed time times date dates due deadline before after
""".split())

# The writer phrases a to-do as an instruction -- "Check on", "Confirm",
# "Follow up", "Pack", "Purchase" -- and the email never says those words;
# it says "low balance" and the row says "add funds". Measured on the
# first live morning (2026-09-02): "Add funds to Jasper's MySchoolBucks
# lunch account" was dropped from "MySchoolBucks Low Balance Notification",
# and "Check on Luna's three unscored past-due assignments" from "LUNA
# ROSALIE KNIGHTSTON's Grading Notification" -- both the right email. The
# verb is the model's framing, not evidence about the source.
_IMPERATIVE = frozenset("""
add check confirm follow purchase pack send read verify watch gather reply
contact call text fill upload download print arrange schedule book order
review update renew make bring bring pay buy note remember respond attend
prepare finish look visit drop pick provide share speak reserve request
enroll keep resolve view monitor turn take
""".split())


def distinctive_tokens(text):
    """Words specific enough to identify WHICH email a row came from.

    Long words and anything with a digit; stopwords and kid-digest
    boilerplate removed. "Maddie Squishy Dumpling Birthday" survives;
    "Register for the first day of school" leaves nothing, and a row
    with nothing distinctive is one this check must decline to judge.
    """
    words = re.findall(r"[a-z0-9']+", (text or '').lower())
    out = []
    for w in words:
        w = w.strip("'")
        # "Luna's" in the row, "LUNA" in the mail. Same word.
        if w.endswith("'s"):
            w = w[:-2]
        if not w or w in _STOPWORDS or w in _GENERIC or w in _IMPERATIVE:
            continue
        if len(w) >= 4 or any(c.isdigit() for c in w):
            out.append(w)
    return out


# A row must carry at least this many distinctive words before the check
# has any opinion, and this share of them must appear in the email.
MIN_DISTINCTIVE = 3
SUPPORT_THRESHOLD = 0.5
MIN_MISSING = 2
# Real words (URLs excluded) an email must carry before its silence about
# a row counts as disagreement. See body_is_a_stub.
#
# MEASURED, not picked. The first try at 25 broke the case this whole
# feature exists for: the Wildwood enrichment mail that was serving
# Maddie's birthday party is 22 real words ("...is pleased to offer Junior
# Mystery Adventures on Thursdays 3:00-4:00 PM through November 19...").
# A substantive school email can be that short, so the floor has to sit
# well under it. The stubs it must catch are far shorter -- "The schedule
# is attached." plus a URL is four. 12 clears every real email in the
# fixtures with room and still refuses the link-and-attachment stub.
#
# The bias is deliberate: a wrong CLEAR costs a subject search instead of
# a direct open, while a blocked clear leaves a stranger's email opening.
# When in doubt, clear.
STUB_BODY_WORDS = 12


def link_support(row, email):
    """Does `email` actually contain what `row` says?

    Returns (verdict, detail). Verdicts:
      supported     enough of the row's distinctive words are in the mail
      unsupported   they are not -- this link is very likely wrong
      insufficient  the row says nothing distinctive; no opinion
    """
    title = (row.get('title') or row.get('task') or '')
    # The kid pill is attribution, not evidence: a class-wide "First Day
    # of School Reminders" never says "Reid", the writer put the name in.
    # Third live morning (2026-09-04): that row and "Register Isabelle
    # for Girl Scouts troop 32605" (troop number found in the email)
    # were both dropped because the kid's name counted as a missing word.
    kid = set(distinctive_tokens(
        str(row.get('child') or row.get('child_name') or '')))
    all_tokens = [t for t in dict.fromkeys(distinctive_tokens(title))
                  if t not in kid]
    # "East Side Elementary: Yom Kippur -- schools closed". The school's
    # own mail never names the school, so the words before a short "Org:"
    # prefix are the renderer's framing, not evidence. Measured on the
    # first live morning (2026-09-02): that row was dropped from
    # "Accepted: Yom Kippur - Schools Closed", the calendar notice for
    # exactly that day. So the SUBSTANCE after the prefix is judged first:
    # if every substantive word is in the email, the link stands whatever
    # the prefix says. The prefix is still counted when the substance is
    # too thin to judge on its own -- "GYFL Flag Football: first practice"
    # has nothing distinctive after the colon, and GYFL is the evidence.
    head, sep, tail = title.partition(': ')
    tail_tokens = []
    if sep and tail.strip() and len(head.split()) <= 5:
        tail_tokens = [t for t in dict.fromkeys(distinctive_tokens(tail))
                       if t not in kid]
    if sep and tail.strip() and len(head.split()) <= 5 and not tail_tokens:
        # "East Side Elementary: first day of school" -- nothing after the
        # prefix survives the boilerplate filter, so the only distinctive
        # words are the school's name, which its own mail never says.
        # There is nothing to check; declining is the honest answer.
        return ('insufficient', {'distinctive': all_tokens, 'found': []})
    tokens = (tail_tokens if len(tail_tokens) >= MIN_DISTINCTIVE
              else all_tokens)
    if len(tokens) < MIN_DISTINCTIVE:
        return ('insufficient', {'distinctive': tokens, 'found': []})

    # The sender is part of the email. Jodi's Gym's "Classes Start Next
    # Week" never says "Jodi" in its body -- the name is in the From
    # header -- and on the second live morning (2026-09-03) that link
    # was dropped for it. An email FROM the org a row names is evidence
    # the row came from it, as good as the body saying the name.
    em = email or {}
    hay_words = re.findall(
        r"[a-z0-9']+",
        ('%s %s %s' % (em.get('subject') or '',
                       em.get('sender') or em.get('from') or '',
                       em.get('body') or '')).lower())
    hay_words = [w[:-2] if w.endswith("'s") else w for w in hay_words]
    haystack = ' %s ' % ' '.join(w.strip("'") for w in hay_words)
    def _in(t):
        return (' %s ' % t) in haystack

    # Substance-first: every substantive word present means this IS the
    # email, whatever the org prefix says.
    if tail_tokens and all(_in(t) for t in tail_tokens):
        return ('supported', {'distinctive': tail_tokens,
                              'found': list(tail_tokens), 'share': 1.0})

    found = [t for t in tokens if _in(t)]
    share = len(found) / float(len(tokens))
    missing = len(tokens) - len(found)
    # Unsupported needs a real signal, not a paraphrase: below half, at
    # least two words the email never says, and -- when the title is
    # short -- NOTHING distinctive found at all. "JV tennis: practice
    # cancelled" against "NO JVV practice this week" shares one word of
    # three; that is the writer's phrasing, not a different email.
    unsupported = (share < SUPPORT_THRESHOLD and missing >= MIN_MISSING
                   and (not found or len(tokens) >= 5))
    verdict = 'unsupported' if unsupported else 'supported'
    return (verdict, {'distinctive': tokens, 'found': found,
                      'share': round(share, 2)})


def audit_link_support(parsed, emails=None, sample=12):
    """Report-only. What WOULD the content check do to this letter?

    Changes nothing. Rows whose linked email is not in this window are
    counted separately and never judged -- there is no text to check
    them against, and that population is the honest limit on how much
    of the problem this can reach.
    """
    parsed = parsed or {}
    rows = [r for r in ((parsed.get('events') or [])
                        + (parsed.get('action_items') or []))
            if isinstance(r, dict)]
    by_id = {}
    for em in (emails or []):
        if isinstance(em, dict):
            gid = (em.get('gmail_id') or em.get('id') or '').strip()
            if gid:
                by_id[gid] = em

    out = {'rows': len(rows), 'linked': 0, 'supported': 0, 'unsupported': 0,
           'insufficient': 0, 'email_not_in_window': 0, 'examples': []}
    for row in rows:
        gid = (row.get('gmail_id') or '').strip()
        if not gid:
            continue
        out['linked'] += 1
        em = by_id.get(gid)
        if em is None:
            out['email_not_in_window'] += 1
            continue
        verdict, detail = link_support(row, em)
        out[verdict] += 1
        if verdict == 'unsupported' and len(out['examples']) < sample:
            out['examples'].append({
                'row': (row.get('title') or row.get('task') or '')[:80],
                'links_to_subject': (em.get('subject') or '')[:80],
                'words_the_email_does_not_have': [
                    t for t in detail['distinctive']
                    if t not in detail['found']][:8],
            })
    print('[link-support] SHADOW rows=%s linked=%s supported=%s '
          'unsupported=%s insufficient=%s email_not_in_window=%s'
          % (out['rows'], out['linked'], out['supported'],
             out['unsupported'], out['insufficient'],
             out['email_not_in_window']))
    for ex in out['examples'][:5]:
        print('[link-support] WOULD DROP %r -> %r (missing: %s)'
              % (ex['row'], ex['links_to_subject'],
                 ', '.join(ex['words_the_email_does_not_have'])))
    return out


def content_gate_enabled():
    """SOURCE_LINK_CONTENT_GATE (unset = ON, kill switch).

    A "See email" link ships only when the email it points to actually
    contains the row's distinctive words. The 1.0 guarantee, restored
    as a check. Set to 0 to restore the pre-gate letter byte for byte.
    Chained in practice to SOURCE_LINK_PROOF: `oneshot_digest.
    _gate_source_links` never calls the gate when that switch is
    explicitly 0, so one flag rolls the whole link chain back.
    SUNSET: permanent kill switch until two clean weeks with no wrong
    link reported, then delete the flag and make the gate unconditional.
    """
    import os
    raw = (os.environ.get('SOURCE_LINK_CONTENT_GATE') or '').strip().lower()
    return raw not in ('0', 'false', 'no', 'off')


def _normalize_text(value):
    return ' '.join(re.findall(r"[a-z0-9']+", (value or '').lower()))


MIN_QUOTE_WORDS = 3


def find_by_quote(quote, emails):
    """Emails whose text contains `quote` verbatim (case and whitespace
    folded). The writer is asked for a short phrase copied EXACTLY from
    the source email; a phrase it made up appears in no email and so
    proves nothing, which is the failure mode we want."""
    q = _normalize_text(quote)
    if len(q.split()) < MIN_QUOTE_WORDS:
        return []
    hits = []
    for em in (emails or []):
        if not isinstance(em, dict):
            continue
        hay = _normalize_text('%s %s' % (em.get('subject') or '',
                                         em.get('body') or ''))
        if q and q in hay:
            hits.append(em)
    return hits


_MIN_COPY_ORIGINAL_CHARS = 40
_MAX_FORWARDER_CHARS = 200

_FORWARD_MARKER = re.compile(
    r'^\s*(?:-+\s*forwarded message\s*-+|begin forwarded message:)\s*$',
    re.I)
_FORWARD_HEADER = re.compile(
    r'^\s*(from|date|sent|subject|to|cc|reply-to)\s*:(.*)$', re.I)
# Words that could mean the forwarder is telling us something changed.
_SUPERSEDING_WORDS = re.compile(
    r'\b(?:moved|moving|move|changed|change|changes|rescheduled|reschedule|'
    r'cancelled|canceled|cancel|postponed|postpone|update|updated|correction|'
    r'corrected|instead|now|new|no\s+longer|wrong|not)\b', re.I)


def message_id(record):
    if not isinstance(record, dict):
        return ''
    return str(record.get('gmail_id') or record.get('id') or '').strip()


_message_id = message_id


def verified_owner(records):
    """The one mailbox owner every record is stamped with, or '' when the
    records do not all carry the same non-empty owner stamp or any of them
    names a different owner under another key. Records are emails or rows."""
    if not isinstance(records, (list, tuple)) or not records:
        return ''
    if not all(isinstance(rec, dict) for rec in records):
        return ''
    owners = {str(rec.get('source_mailbox_user_id') or '').strip()
              for rec in records}
    if len(owners) != 1 or '' in owners:
        return ''
    owner = next(iter(owners))
    for rec in records:
        for key in ('mailbox_user_id', 'user_id'):
            other = str(rec.get(key) or '').strip()
            if other and other != owner:
                return ''
    return owner


def _verified_owner(hits):
    """True when every hit is stamped with the same mailbox owner and no
    hit names a different one under another key."""
    return bool(verified_owner(hits))


def _sender_address(em):
    from email.utils import parseaddr
    raw = em.get('sender') or em.get('from') or ''
    return parseaddr(str(raw))[1].strip().lower()


def _forwarded_whole(candidate, em):
    """True when `em` is `candidate` forwarded as it was, with a few
    harmless words on top and nothing added underneath."""
    from email.utils import parseaddr
    lines = str(em.get('body') or '').splitlines()
    marker = next((i for i, line in enumerate(lines)
                   if _FORWARD_MARKER.match(line)), None)
    if marker is None:
        return False
    own_words = ' '.join(lines[:marker]).strip()
    if (len(own_words) > _MAX_FORWARDER_CHARS
            or re.search(r'\d', own_words)
            or _SUPERSEDING_WORDS.search(own_words)):
        return False
    i = marker + 1
    while i < len(lines) and not lines[i].strip():
        i += 1
    header = {}
    while i < len(lines):
        found = _FORWARD_HEADER.match(lines[i])
        if not found:
            break
        header.setdefault(found.group(1).lower(), found.group(2).strip())
        i += 1
    sender = _sender_address(candidate)
    if not sender or parseaddr(header.get('from', ''))[1].strip().lower() != sender:
        return False
    subject = normalize_subject(candidate.get('subject'))
    if not subject or normalize_subject(header.get('subject')) != subject:
        return False
    return (_normalize_text('\n'.join(lines[i:]))
            == _normalize_text(candidate.get('body')))


def original_among_copies(hits):
    """The first email, when every later hit is that same email again.

    A quote found in two emails is ambiguous when they are different
    emails that share a phrase. It is not ambiguous when the later ones
    are the first one re-sent or forwarded whole: the first email is the
    source. Returns None unless all of these hold:

    - every hit carries the same non-empty `source_mailbox_user_id`, and
      none names a different owner under `mailbox_user_id` or `user_id`;
    - every hit has its own message id, and no two share one;
    - every hit has a readable receipt time;
    - the earliest hit (smaller id on a tie) has a body long enough to
      mean something;
    - each later hit is either the same subject and body word for word,
      or a forward of the earliest one: a forwarded-message marker, a
      header block naming the earliest email's sender and subject, the
      earliest body after it with nothing added, and only a few
      harmless words from the forwarder (no digits, nothing that says
      something moved, changed or was cancelled).

    A reply that quotes the old email under new words, a forward that
    comments on a change, and two different newsletters that only share
    the quoted phrase all return None.
    """
    if not isinstance(hits, (list, tuple)) or len(hits) < 2:
        return None
    if not all(isinstance(em, dict) for em in hits):
        return None
    if not _verified_owner(hits):
        return None
    ids = [_message_id(em) for em in hits]
    if '' in ids or len(set(ids)) != len(ids):
        return None
    from stated_time import _received
    stamped = []
    for em in hits:
        when = _received(em)
        if when is None:
            return None
        stamped.append((when, _message_id(em), em))
    stamped.sort(key=lambda item: (item[0], item[1]))
    candidate = stamped[0][2]
    body = _normalize_text(candidate.get('body'))
    if len(body) < _MIN_COPY_ORIGINAL_CHARS:
        return None
    subject = _normalize_text(candidate.get('subject'))
    for _when, _gid, em in stamped[1:]:
        identical = (_normalize_text(em.get('body')) == body
                     and _normalize_text(em.get('subject')) == subject)
        if not identical and not _forwarded_whole(candidate, em):
            return None
    return candidate


def enforce_link_support(parsed, emails=None, act=True):
    """The gate. Same walk as audit_link_support, and when `act` is
    true an unsupported row loses its link AND the subject + sender that
    were stamped from that same wrong email (the lcfreeman class: the
    stored pair is self-consistent and entirely wrong, so a kept subject
    became a Gmail search for the WRONG subject and `_v2_prefix_program`
    still renamed the row after the wrong org). The row itself stays;
    it renders with no See email button and no org prefix. Returns the
    stats.

    `insufficient` (no opinion) touches nothing. A row whose linked
    email is not in this window is left alone: no text to check
    against. Those are cleaned at the store by the repair drawer, once,
    so they stop arriving here.
    """
    parsed = parsed or {}
    rows = [r for r in ((parsed.get('events') or [])
                        + (parsed.get('action_items') or []))
            if isinstance(r, dict)]
    by_id = {}
    for em in (emails or []):
        if isinstance(em, dict):
            gid = (em.get('gmail_id') or em.get('id') or '').strip()
            if gid:
                by_id[gid] = em

    out = {'rows': len(rows), 'linked': 0, 'supported': 0, 'unsupported': 0,
           'insufficient': 0, 'email_not_in_window': 0, 'dropped': 0,
           'examples': []}
    for row in rows:
        gid = (row.get('gmail_id') or '').strip()
        if not gid:
            continue
        out['linked'] += 1
        em = by_id.get(gid)
        if em is None:
            out['email_not_in_window'] += 1
            continue
        verdict, detail = link_support(row, em)
        out[verdict] += 1
        if verdict != 'unsupported':
            continue
        if len(out['examples']) < 12:
            out['examples'].append({
                'row': (row.get('title') or row.get('task') or '')[:80],
                'links_to_subject': (em.get('subject') or '')[:80],
                'words_the_email_does_not_have': [
                    t for t in detail['distinctive']
                    if t not in detail['found']][:8],
            })
        if act:
            row['gmail_id'] = ''
            # The subject and sender came from the same wrong email as the
            # id; keeping them keeps the wrong search and the wrong org
            # prefix. Every twin of each field goes with it.
            for key in ('source_email_id', 'source_subject', 'source_sender',
                        'source_from', 'source_domain'):
                if key in row:
                    row[key] = ''
            print('[source-link] cleared subject+sender for %s'
                  % (row.get('title') or row.get('task') or ''))
            out['dropped'] += 1

    mode = 'GATE' if act else 'SHADOW'
    print('[link-support] %s rows=%s linked=%s supported=%s unsupported=%s '
          'insufficient=%s email_not_in_window=%s dropped=%s'
          % (mode, out['rows'], out['linked'], out['supported'],
             out['unsupported'], out['insufficient'],
             out['email_not_in_window'], out['dropped']))
    for ex in out['examples'][:5]:
        print('[link-support] %s %r -> %r (missing: %s)'
              % ('DROPPED' if act else 'WOULD DROP', ex['row'],
                 ex['links_to_subject'],
                 ', '.join(ex['words_the_email_does_not_have'])))
    return out


# --------------------------------------------------------------------
# The store, cleaned once. Rows minted before the gate carry ids the
# gate never saw. Fetch each linked email's text and ask the same
# question; a row the email does not support loses its link.

VERDICT_CONTENT_UNLINK = 'unlink'


def body_is_a_stub(body):
    """True when an email's readable text is too thin to disagree with a
    row -- its substance is in an attachment, an image, or a linked deck.

    The store cleanup reads Gmail with a deliberately light reader (text
    parts only, no PDF or OCR work), so a "schedule attached" mail comes
    back as one sentence and a URL. Against that, "the email never says
    these words" is true of every row and proves nothing. Found in the
    first fleet cleanup report (2026-09-05): a real "Kindergarten
    Transition Day (8:30am-11:30am, No Lunch)" was queued to be cleared
    off "Kindergarten 2026 Transition Schedule", and "Pay Ayden's $65
    3rd-grade class fee" off "Back to School Night Slides" -- both
    plainly the right email, both with the detail in a file we do not
    open.

    Words, not characters, and URLs do not count as words: a genuinely
    short human email ("Practice is cancelled tonight, see you
    Thursday") is real evidence and must still be able to prove a link
    wrong. Only the link-and-attachment stub is excused.

    This lives here and not in link_support on purpose. At send time the
    bodies are the full ones the writer read, so there is no stub class
    to protect against, and a floor there would quietly weaken the gate
    that is working.
    """
    text = re.sub(r'https?://\S+', ' ', str(body or ''))
    return len(re.findall(r"[A-Za-z][A-Za-z'-]+", text)) < STUB_BODY_WORDS


def plan_content_repairs(rows, body_for, max_ids=MAX_IDS_DEFAULT):
    """Decide, for stored rows, which links the linked email does not
    support. `body_for(gmail_id) -> (subject, body) or
    (subject, body, sender) or None`. Same action shape as plan_repairs
    so apply_repairs writes both."""
    rows = [r for r in (rows or []) if isinstance(r, dict)]
    ids = _distinct_ids(rows)[:max_ids]
    in_scope = set(ids)
    cache = {}

    def _email(gid):
        if gid not in cache:
            try:
                got = body_for(gid)
            except Exception as e:                       # noqa: BLE001
                print(f'[source-repair] body read failed {gid}: {e}')
                got = None
            cache[gid] = got
        return cache[gid]

    actions = []
    stats = {'rows': len(rows), 'checked': 0, 'supported': 0,
             'unsupported': 0, 'insufficient': 0, 'unreadable': 0,
             'thin_evidence': 0, 'out_of_scope': 0, 'ids_read': 0}
    for row in rows:
        gid = (row.get('source_email_id') or '').strip()
        if not gid:
            continue
        if gid not in in_scope:
            stats['out_of_scope'] += 1
            continue
        got = _email(gid)
        if not got:
            stats['unreadable'] += 1
            continue
        subject, body = got[0], got[1]
        sender = got[2] if len(got) > 2 else ''
        stats['checked'] += 1
        verdict, detail = link_support(
            {'title': row.get('label') or '',
             'child': row.get('child_name') or row.get('child') or ''},
            {'subject': subject, 'body': body, 'sender': sender})
        stats[verdict] += 1
        if verdict == 'unsupported' and body_is_a_stub(body):
            # Too little readable text to disagree with. No opinion; the
            # link stands. Counted apart so the rate is visible.
            stats['unsupported'] -= 1
            stats['thin_evidence'] = stats.get('thin_evidence', 0) + 1
            continue
        if verdict != 'unsupported':
            continue
        actions.append({
            'kind': row.get('kind'), 'row_id': row.get('id'),
            'label': row.get('label'), 'verdict': VERDICT_CONTENT_UNLINK,
            'from_id': gid, 'to_id': '',
            'claimed': row.get('source_subject') or '',
            'opens': subject,
            'why': 'the linked email does not contain: %s' % ', '.join(
                t for t in detail['distinctive'] if t not in detail['found']),
        })
    stats['ids_read'] = len(cache)
    return actions, stats
