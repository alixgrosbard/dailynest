"""A camp's last day is only a date when an email says so.

Alix 2026-08-26, about a row in her own 8:16am briefing: "this is wrong.
it is made up. the last day of camp was last week and I don't know where
you would have gotten this sept 4 date."

    FRI, SEP 4
    Ramapo Country Day Camp: last day          [Jack]
    Last day of Summer Camp 2026.
    + Calendar

Traced end to end from the sent HTML, not from a theory. The row is
`kind=event id=1d6703c3-19b5-4c8f-8024-1dfe424ccfd6`, and its own "See
email" link resolves to Gmail message `1a0394d6f9da83b0` — sender
`alixgrosbard+cc@gmail.com`, subject "Your Day Ahead 08/25/2026", a
third-party assistant's daily round-up. That email contains:

  * the word "Ramapo" ZERO times,
  * no camp last day at all,
  * exactly one September 4: "ECFS: Submit mandatory Parent ID photos by
    Fri, Sep 4 for building access",
  * and, three sentences earlier, "Jack: Basketball League season ends
    today" and "Lucie & Jack: Summer session ends for NYC Elite
    Gymnastics".

So the row is a three-way fusion of one email's unrelated parts: the
END language came from the gymnastics/basketball lines, the DATE came
from the ECFS photo-ID deadline, and the CAMP NAME came from the roster
(`children.camp`) because prompt rule 5 tells the writer to name the
camp on a bare "last day". No email anywhere said Ramapo's last day was
September 4. Ramapo's real last day was Friday 2026-08-21.

INVENTED, not stale. Her run conserved three events and all three were
Lucie's Pre-K transition days; this row was minted that morning.

The guard: a dated session-END row whose title names one of the camps
the family TYPED must be able to point at a source email that NAMES
that camp. When it cannot, keep the row and drop the date. Undate,
never hide — a dateless "last day of camp" is honest, a Friday she
might add to her real calendar is not. Same action and precedent as
`camp_week_stale`, `titled_date_stale` and
`COMMUNITY_NEWS_DEADLINE_GUARD`.

The evidence is the EMAIL text, never the row's own fields. Title,
description and `source_subject` are all written by the same model that
minted the claim, so letting them vouch for it proves nothing — the
description here reads "Last day of Summer Camp 2026." and is exactly
as invented as the date. Reading the cited email instead is the same
move `ghost_name_findings` already makes for a hallucinated kid name.

Deliberately narrow, because the cheap version of this eats real rows:

  * Only camps from `children.camp`. A school's "last day of school"
    comes off a published calendar and is never touched.
  * Only session ENDS. "Last day to register" is a deadline on an
    offer, not the end of a session, and keeps its date.
  * A row we cannot trace is LEFT ALONE and logged — no cited email, or
    a cited email that has aged out of the window. Silence we cannot
    read is not evidence of absence, and undating a correct row has its
    own cost.
  * Store-floor rows (`_from_store` / `_conserved`) are skipped, like
    every other detector — those dates came from 1.0's store.
"""
import os
import re

_END_PHRASES = (
    'last day', 'final day', 'last session', 'final session',
    'session ends', 'session end', 'camp ends', 'camp closes',
    'closing day', 'camp is over', 'summer ends',
)

# "Last day TO register" / "last day FOR early bird" is a deadline on an
# offer, not the end of a session the child attends. Those keep their date.
_DEADLINE_TAIL_RE = re.compile(
    r'\b(?:last|final)\s+(?:day|chance|call)\s+(?:to|for)\b', re.IGNORECASE)


def guard_enabled():
    """ONESHOT_CAMP_MILESTONE_EVIDENCE (default OFF). Undate a camp
    session-end row when the email it cites never names that camp — the
    Sep 4 "Ramapo Country Day Camp: last day" whose source email said
    "Ramapo" zero times (Alix 2026-08-26). Keeps the row, drops the day,
    so it stops carrying a + Calendar button for a date no email states.
    OFF is byte-identical but still logs what it would have done, so the
    flip is a read and not a guess. SUNSET: retire (make unconditional,
    delete the flag) once ON two clean weeks with no correct camp
    last-day row losing its date."""
    raw = (os.environ.get('ONESHOT_CAMP_MILESTONE_EVIDENCE') or '')
    return raw.strip().lower() in ('1', 'true', 'yes', 'on')


def roster_camp_names(children):
    """Only the camps the PARENT typed (`children.camp`). A typed camp is
    the value the writer is handed as this family's camp, which is what
    it reaches for when an email mentions an unnamed camp. Schools and
    inbox-detected programs stay out."""
    names = []
    seen = set()
    for child in children or []:
        if not isinstance(child, dict):
            continue
        raw = child.get('camp') or ''
        if not isinstance(raw, str):
            continue
        for part in raw.split(','):
            name = part.strip()
            if len(name) < 4:
                continue
            key = name.lower()
            if key not in seen:
                seen.add(key)
                names.append(name)
    return names


def is_session_end_title(title):
    """A row announcing the END of a session the child attends."""
    t = (title or '').strip().lower()
    if not t:
        return False
    if _DEADLINE_TAIL_RE.search(t):
        return False
    return any(p in t for p in _END_PHRASES)


def source_text_index(emails):
    """gmail_id -> that email's own words (sender + subject + body).

    Same shape the grade-level and audience-fit vetoes already build, so
    the evidence a detector reads is the evidence the writer was given.
    """
    index = {}
    for em in emails or []:
        if not isinstance(em, dict):
            continue
        gid = str(em.get('gmail_id') or em.get('id') or '').strip()
        if not gid:
            continue
        index[gid] = ' '.join(str(em.get(k) or '') for k in (
            'sender', 'subject', 'body', 'snippet'))
    return index


def cited_source_id(row):
    """The Gmail id this row points its own "See email" link at."""
    if not isinstance(row, dict):
        return ''
    for key in ('gmail_id', 'source_email_id'):
        gid = str(row.get(key) or '').strip()
        if gid:
            return gid
    return ''


def titled_camp(title, camps, names_org):
    """The roster camp this row's title claims, or ''. `names_org` is
    passed in so this module and the letter's other org logic share one
    comparator instead of growing a second one."""
    if not is_session_end_title(title):
        return ''
    for camp in camps:
        if names_org(title, camp):
            return camp
    return ''


def findings(parsed, children, emails, names_org, is_store_floor):
    """Undate findings in the shape the 2.0 detector registry expects.

    OFF still SCANS and logs one `[camp-milestone] SHADOW` line, then
    returns nothing. The rendered letter is byte-identical either way,
    and it is the only way to size this before flipping: the "<Camp>:
    last day" shape turned up in four of five letters sampled on
    2026-08-26, and whether each one is traceable can only be answered
    inside that family's own run. Same read-before-you-flip move as
    `[membership-org] SHADOW` and `[promotion-gate] would_withhold`.
    """
    camps = roster_camp_names(children)
    if not camps:
        return []
    index = source_text_index(emails)
    out = []
    candidates = 0
    untraceable = 0
    for kind, key, title_key, date_key in (
            ('event', 'events', 'title', 'date'),
            ('action', 'action_items', 'task', 'deadline')):
        for idx, row in enumerate((parsed or {}).get(key) or []):
            if not isinstance(row, dict) or is_store_floor(row):
                continue
            if not str(row.get(date_key) or '').strip():
                continue
            title = (row.get(title_key) or '').strip()
            camp = titled_camp(title, camps, names_org)
            if not camp:
                continue
            candidates += 1
            gid = cited_source_id(row)
            source = index.get(gid) or ''
            if not source:
                # No cited email, or one that has aged out of the
                # window. We cannot read the silence, so we do not act
                # on it.
                untraceable += 1
                print('[camp-milestone] untraceable, date kept: '
                      f'{title[:70]!r} (camp {camp!r}, src {gid or "none"!r})')
                continue
            if names_org(source, camp):
                continue
            out.append({
                'kind': kind,
                'idx': idx,
                'title': title,
                'cls': 'camp_milestone_unevidenced',
                'action': 'undate',
                'severity': 'fixable',
                'reason': ('the email this row cites never names %s, so '
                           'its last day is not a date we can state'
                           % camp),
                'keep': None,
            })
    if not guard_enabled():
        if candidates:
            print('[camp-milestone] SHADOW candidates=%d would_undate=%d '
                  'untraceable=%d titles=%s' % (
                      candidates, len(out), untraceable,
                      [f['title'][:60] for f in out]))
        return []
    return out
