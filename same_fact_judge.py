"""An AI judge for the near misses the word comparator cannot settle.

Alix, 2026-10-04 ("we need to fix this"): delivered letters still printed
one fact as two rows. "Greenwich Pediatric Dental: Oliver" next to
"Greenwich Pediatric Dental: Oliver's appointment" (Becky Katz Davis, same
email, same day, same 9:30), a dribbl makeup class with and without its
date (Jordan Kafenbaum). `row_hygiene.are_duplicates` decides on words, and
a rule per case is the patching the Oct 3 panel measured: the next wording
will not be in it.

This asks one question the words cannot answer: are these two rows the
same thing the parent has to do or be at? The pairs it is asked about are
the ones the comparator REFUSED but that are close: events with events,
to-dos with to-dos, and an event with a to-do; kids that agree; the same
day, or one row undated, or a multi-day span containing the other's day;
clocks that agree, are missing, or sit within 90 minutes (a 15-minute PSAT
drift and a rebooked tee time both need the judge, not a refusal). No
shared-word test: "Lasting Impact Psychology: appointment" and
"Appointment with Dr. Eugenia Steingold" share nothing and are one visit.
It is never asked about a pair already settled by a hard fact: two dates,
two named kids, two clocks more than 90 minutes apart, two different
numbers, a canceled event beside a live one. For an event beside a to-do
it may also answer "prep": the to-do only prepares for or restates the
event, and becomes the event's gray line instead of a To do row.

Safety, because a wrong fold hides a real row (recoverably, in the Hidden
footer, but still):
  * only "same" folds. "different" and "unsure" leave both rows;
  * "same" needs a short verbatim quote from the rows or the source email
    snippets the judge was shown, found by code (the CHECK_QUOTE_VERIFY
    pattern); a made-up quote downgrades the verdict to "unsure";
  * one call per letter, at most MAX_PAIRS pairs, on the CHECKER's house
    (never the writer's vendor);
  * any error folds nothing and the letter is exactly as it was;
  * the twin is hidden (Hidden footer, one tap back, stored hidden so
    tomorrow's carry-forward does not bring it back), never deleted, and
    the survivor always stays.

Offline renderers and the answer key never call this (no client there);
it runs in the pipeline, where the client and the source emails exist.
"""

from __future__ import annotations

import os
import re
from collections import OrderedDict
from typing import Iterable, List, Optional, Tuple

MAX_PAIRS = 40
CLOCK_WINDOW_MINUTES = 90
EVIDENCE_CHARS = 400
REASON = 'duplicate_fold'

_CACHE_MAX = 500
_CACHE: 'OrderedDict[tuple, tuple]' = OrderedDict()

_GENERIC_TOKENS = frozenset({
    'school', 'class', 'classes', 'day', 'no', 'closed', 'event', 'meeting',
    'program', 'night', 'week', 'session', 'practice', 'game', 'lesson',
    'club', 'team', 'high', 'elementary', 'middle', 'public', 'center'})

_ON_VALUES = ('1', 'true', 'yes', 'on')
_OFF_VALUES = ('0', 'false', 'no', 'off')


def scope() -> str:
    """READ-ONLY for /admin/flags. Names which families the judge runs for.

    Three states, one parser (enabled() calls this, so the page and the
    gate cannot drift):
      * 'off' — explicit 0/false/no/off. Nobody.
      * 'fleet' — unset, blank, or explicit 1/true/yes/on. Every family
        (founder 2026-10-10, after her letters graded clean: "Turn on
        repeat fix for everyone").
      * 'pilot' — the word 'pilot', or any other value. PILOT_ACCOUNTS only.
    An unknown raw value is 'pilot' (the narrower state) and is never echoed.
    SUNSET: delete the switch after two clean fleet weeks graded off
    delivered Resend HTML, or delete the judge if the fleet says no.
    """
    raw = (os.environ.get('SAME_FACT_JUDGE_ENABLED') or '').strip().lower()
    if raw in _OFF_VALUES:
        return 'off'
    if not raw or raw in _ON_VALUES:
        return 'fleet'
    return 'pilot'


def enabled(user_id=None) -> bool:
    """Whether this family's letter may call the judge. Read at call time.

    Unset = every family (2026-10-10; the founder-only pilot ran Oct 9-10).
    Explicit 0 = nobody. 'pilot' = the pilot accounts only, and that account
    lookup fails closed. Render's env-var cap is full, so the default lives
    here. OFF
    means no client is built and no model is called; the word-proved folds
    still run. SUNSET: same as scope().
    """
    mode = scope()
    if mode == 'fleet':
        return True
    if mode == 'off':
        return False
    return _pilot_user(user_id)


# Founder first; widen after her delivered letters are graded clean.
PILOT_ACCOUNTS = frozenset({'alixgrosbard@gmail.com'})


def _pilot_user(user_id) -> bool:
    if not user_id or not PILOT_ACCOUNTS:
        return False
    try:
        from database import Database
        user = Database().get_user(user_id) or {}
        return (user.get('email') or '').strip().lower() in PILOT_ACCOUNTS
    except Exception:  # noqa: BLE001
        return False


_NUMBER_RE = re.compile(r'\d+')
_YEAR_RE = re.compile(r'(?:19|20)\d\d')


def _kind_key(kind: str) -> str:
    return 'events' if kind == 'event' else 'action_items'


def _title(row, kind) -> str:
    import row_hygiene as rh
    return rh.row_title(row, kind)


_CLOCK_TEXT_RE = re.compile(
    r'(?i)\b\d{1,2}:\d{2}(?:\s*[ap]\.?m\.?)?|\b\d{1,2}\s*[ap]\.?m\b\.?')


def _numbers(row, kind) -> set:
    """The numbers in a title that name WHICH one it is (Game 1, Week 2),
    not a clock time written into it ("1:30 PM tee time" rebooked to
    "2:20 PM tee time" is the same tee time)."""
    text = _CLOCK_TEXT_RE.sub(' ', _title(row, kind))
    return {n.lstrip('0') or '0' for n in _NUMBER_RE.findall(text)
            if not _YEAR_RE.fullmatch(n)}


def _visible(row) -> bool:
    return (isinstance(row, dict) and not row.get('_check_hidden')
            and not row.get('dismissed_at')
            and row.get('done') not in (True, 1, '1'))


def _content_tokens(row, kind, kid_names, org_names) -> frozenset:
    import row_hygiene as rh
    title = rh.without_kid_prefix(_title(row, kind), kid_names)
    toks = rh.significant_tokens(rh.strip_org_prefix(title, org_names),
                                 kid_names, org_names)
    return frozenset(t for t in toks if t not in _GENERIC_TOKENS)


def _roster(children) -> Tuple[list, object]:
    import row_hygiene as rh
    kid_names = [str(c.get('name') or '').strip() for c in (children or [])
                 if isinstance(c, dict) and str(c.get('name') or '').strip()]
    return kid_names, rh.org_names_from_children(children)


def _day_of(row, kind) -> str:
    import row_hygiene as rh
    return rh.row_date(row, kind)


def _span_of(row, kind) -> Tuple[str, str]:
    """(first day, last day) of a row; ('', '') when undated."""
    import row_hygiene as rh
    day = rh.row_date(row, kind)
    if not day:
        return '', ''
    end = str(row.get('end_date') or '').strip()[:10]
    return day, (end if re.match(r'^\d{4}-\d{2}-\d{2}$', end) and end > day else day)


def _day_distance(a, ka, b, kb, same_source) -> Optional[int]:
    """How far apart in time two rows are, or None when they cannot be the
    same fact: 0 for the same day or a span that contains the other's day,
    1 when one is undated, otherwise None. Two undated rows need one email."""
    a0, a1 = _span_of(a, ka)
    b0, b1 = _span_of(b, kb)
    if not a0 and not b0:
        return 1 if same_source else None
    if not a0 or not b0:
        return 1
    if a0 <= b0 <= a1 or b0 <= a0 <= b1:
        return 0
    return None


def _clocks_ok(ca, cb) -> bool:
    import row_hygiene as rh
    if not (ca and cb) or ca == cb:
        return True
    return rh.clocks_are_minutes_apart(ca, cb, CLOCK_WINDOW_MINUTES)


def _near_miss(pair_kind, a, b, kid_names, org_names):
    """None when the pair is settled or cannot be one fact; else a sort key
    (smaller = better): day distance, then more shared words, then same
    email. ``pair_kind`` is 'event', 'action', or 'cross' (a = event,
    b = to-do)."""
    import row_hygiene as rh
    ka = 'event' if pair_kind in ('event', 'cross') else 'action'
    kb = 'action' if pair_kind in ('action', 'cross') else 'event'
    if not (_visible(a) and _visible(b)):
        return None
    if rh.is_curated(a) and rh.is_curated(b):
        return None
    if pair_kind == 'event' and (rh.is_published_calendar_row(a)
                                 and rh.is_published_calendar_row(b)):
        return None
    ta, tb = _title(a, ka), _title(b, kb)
    if not ta or not tb:
        return None
    if not rh._kids_compatible(rh.effective_kid(a, ka, kid_names),
                               rh.effective_kid(b, kb, kid_names)):
        return None
    same_source = bool(rh.source_id(a) and rh.source_id(a) == rh.source_id(b))
    dist = _day_distance(a, ka, b, kb, same_source)
    if dist is None:
        return None
    if not _clocks_ok(rh.row_clock(a), rh.row_clock(b)):
        return None
    na, nb = _numbers(a, ka), _numbers(b, kb)
    if na and nb and na != nb:
        return None                      # Game 1 / Game 6, Week 2 / Week 3
    if rh.status_conflict(ta, tb):
        return None                      # a canceled event beside a live one
    if pair_kind == 'cross':
        if rh.event_is_its_own_todo(a, b, kid_names, org_names):
            return None                  # settled: the fold already has it
    elif rh.are_duplicates(a, b, pair_kind, kid_names, org_names):
        return None                      # settled: the fold already has it
    if pair_kind == 'event' and (rh.closure_copy_twin(a, b, kid_names, org_names)
                                 or rh.closure_copy_twin(b, a, kid_names, org_names)):
        return None                      # the renderer's own pass folds these
    shared = len(_content_tokens(a, ka, kid_names, org_names)
                 & _content_tokens(b, kb, kid_names, org_names))
    return (dist, -shared, -int(same_source))


def candidates(rows, roster, cap: int = MAX_PAIRS) -> List[tuple]:
    """Near-miss pairs from ``rows``, a list of ``(kind, row)``, best first
    (smallest day distance, then most shared words). Returns
    ``[(pair_kind, a, b), ...]``: ``'event'`` and ``'action'`` pairs keep
    the order of ``rows``; a ``'cross'`` pair is always (event, to-do)."""
    kid_names, org_names = _roster(roster)
    scored = []
    items = [(k, r) for k, r in (rows or []) if isinstance(r, dict)]
    for i, (ka, a) in enumerate(items):
        for kb, b in items[i + 1:]:
            if ka == kb:
                pair = (ka, a, b)
            elif ka == 'event':
                pair = ('cross', a, b)
            else:
                pair = ('cross', b, a)
            try:
                score = _near_miss(*pair, kid_names, org_names)
            except Exception:  # noqa: BLE001
                score = None
            if score is not None:
                scored.append((score, len(scored), pair))
    scored.sort(key=lambda t: (t[0], t[1]))
    return [t[2] for t in scored[:max(0, int(cap))]]


# ---------------------------------------------------------------------------
# The question
# ---------------------------------------------------------------------------

_PROMPT = """You check a family's daily kid briefing before it is sent.

Below are numbered PAIRS of rows from the same briefing. Some pairs are two
EVENTS, some two TO-DOS, some an EVENT (row A) with a TO-DO (row B). For each
pair, decide whether the two rows are THE SAME THING a parent has to do or
be at, written twice (two emails about it, an email and the school's
calendar, or one email worded two ways).

SAME: one event or one task. Both rows would be answered by one action:
the same appointment, the same class, the same day off, the same form, the
same tee time that was rebooked.
DIFFERENT: they could be two separate things: two sessions, two kids'
classes, a registration and the event it is for, a form and a payment,
a game and the team party after it, two steps of one process.
PREP (event-with-to-do pairs only): the to-do only PREPARES FOR or RESTATES
the event, and a parent needs no separate line for it: "RSVP" due on the
event's own day, "pack the white jersey", "dress for photo day". A to-do
with a deadline BEFORE the event's day is never PREP: it is its own dated
ask. A to-do that asks the parent to pay, sign, submit or reply by its own
date is not PREP.
UNSURE: you cannot tell from what is shown.

When in doubt answer UNSURE. Showing one line twice is a small cost;
hiding a real thing a family needs is a large one.

For every SAME or PREP you must give "quote": a short phrase (at least 6
characters) copied EXACTLY from the rows or evidence below that shows they
belong together. No quote, no SAME or PREP.

Kids: {kids}

PAIRS:
{pairs}

Return STRICT JSON, nothing else:
{{"pairs": [{{"n": <pair number>, "verdict": "same" | "prep" | "different" | "unsure", "quote": "<exact phrase or empty>"}}]}}"""


def _field(row, *names) -> str:
    for name in names:
        value = row.get(name)
        if value not in (None, ''):
            return str(value)
    return ''


def _row_text(label, row, kind, evidence) -> Tuple[str, List[str]]:
    """The prompt block for one row, and the evidence strings a quote may
    come from (detail, subject, source excerpt; never the title)."""
    title = _title(row, kind)
    when = _field(row, 'date', 'deadline')
    parts = [f'{label}: {title}']
    # A quote may come from the EVIDENCE only: the row's own detail, the
    # sender's subject or the source email excerpt. A title alone proves
    # nothing ("Dribbl" is in both Dribbl sessions).
    hay = []
    meta = []
    if when:
        end = _field(row, 'end_date')[:10]
        meta.append(f'day {when[:10]}' + (f' to {end}' if end > when[:10] else ''))
    if _field(row, 'time'):
        meta.append(f'time {_field(row, "time")}')
    if _field(row, 'child', 'child_name'):
        meta.append(f'kid {_field(row, "child", "child_name")}')
    if _field(row, 'location'):
        meta.append(f'place {_field(row, "location")[:80]}')
    if meta:
        parts.append('   ' + '; '.join(meta))
    detail = _field(row, 'description')[:200]
    if detail:
        parts.append(f'   detail: {detail}')
        hay.append(_field(row, 'description'))
    subject = _field(row, 'source_subject')
    if subject:
        parts.append(f'   email subject: {subject[:100]}')
        hay.append(subject)
    if evidence:
        parts.append(f'   email says: "{evidence}"')
        hay.append(evidence)
    return '\n'.join(parts), hay


def _evidence(row, kind, emails, kid_names, org_names) -> str:
    """Up to EVIDENCE_CHARS of the row's own source email, around the first
    of its distinctive words. '' when the email cannot be proven to be the
    row's (index hint plus subject proof, or an exact id)."""
    if not emails:
        return ''
    try:
        import oneshot_digest as od
        gid = _field(row, 'gmail_id', 'source_email_id')
        email = None
        if gid:
            email = next((e for e in emails if isinstance(e, dict)
                          and str(e.get('gmail_id') or e.get('id') or '') == gid),
                         None)
        if email is None:
            email = od._source_email_for(row, emails)
        if not email:
            return ''
        body = od.trim_body(str(email.get('body') or email.get('snippet') or ''))
    except Exception:  # noqa: BLE001
        return ''
    body = ' '.join(body.split())
    if not body:
        return ''
    low = body.casefold()
    start = 0
    for tok in sorted(_content_tokens(row, kind, kid_names, org_names), key=len,
                      reverse=True):
        at = low.find(tok[:max(4, len(tok) - 2)])
        if at >= 0:
            start = max(0, at - EVIDENCE_CHARS // 4)
            break
    return body[start:start + EVIDENCE_CHARS]


def _clock_supersession(texts, ca, cb) -> bool:
    """One of the texts says one of the two clocks was replaced ("moved from
    1:30", "rather than 10:30") or names both with a change word
    ("rescheduled ... 2:20 ... 1:30"). The vocabulary drop_superseded_times
    uses; a backup plan ("in case of rain") is not a change."""
    import row_hygiene as rh
    for text in texts:
        text = str(text or '')
        if not text or rh._CONDITIONAL_RE.search(text):
            continue
        if rh._replaced_clock(text, ca) or rh._replaced_clock(text, cb):
            return True
        named = rh._clocks_named(text, '')
        if rh._CHANGE_CUE_RE.search(text) and ca in named and cb in named:
            return True
    return False


def _signature(kind, block, hay, scope='') -> tuple:
    """The cache key: the user plus a hash of EVERYTHING the judge is shown
    for the pair (its prompt block and the evidence a quote must come from).
    A changed detail, subject or source excerpt is a new question, never a
    remembered answer (Astra, PR 633 review). The scope (user) is part of
    the key: the same two rows under another family are asked again."""
    import hashlib
    digest = hashlib.sha256(
        '\x1f'.join([block] + [str(h) for h in hay]).encode('utf-8')
    ).hexdigest()
    return (str(scope or ''), kind, digest)


def judge_model() -> str:
    """The cheap model in the checker's house when the price table lists one
    (a yes/no call over a few short rows), else the checker's own model."""
    from oneshot_digest import deep_review_model
    try:
        from llm_client import check_vendor
        from llm_pricing import LIST_PRICES
        if check_vendor() == 'openai' and 'gpt-5.6-luna' in LIST_PRICES:
            return 'gpt-5.6-luna'
    except Exception:  # noqa: BLE001
        pass
    return deep_review_model()


def assemble_prompt(pairs, emails=None, roster=None):
    """The exact prompt ``judge`` sends, plus the evidence each quote must
    be found in. No model call. Used by the judge and by the cost check."""
    kid_names, org_names = _roster(roster)
    blocks, hays = [], []
    for n, pair in enumerate(pairs, 1):
        block, hay = _pair_block(pair, emails, kid_names, org_names)
        blocks.append(f'PAIR {n} {block}')
        hays.append(hay)
    kids = ', '.join(kid_names) or '(none on file)'
    prompt = _PROMPT.format(kids=kids, pairs='\n\n'.join(blocks))
    return prompt, hays


def _pair_block(pair, emails, kid_names, org_names):
    """One pair's prompt block (without its number) and the evidence a quote
    must be found in."""
    kind, a, b = pair
    ka = 'action' if kind == 'action' else 'event'
    kb = 'event' if kind == 'event' else 'action'
    ta, ha = _row_text('A', a, ka, _evidence(a, ka, emails, kid_names, org_names))
    tb, hb = _row_text('B', b, kb, _evidence(b, kb, emails, kid_names, org_names))
    label = {'event': 'two events', 'action': 'two to-dos',
             'cross': 'event A with to-do B'}[kind]
    return f'({label})\n{ta}\n{tb}', ha + hb


def estimate_list_price(prompt, n_pairs, model='gpt-5.6-luna',
                        output_tokens=None):
    """List-price dollars for one judge call. Input tokens are the prompt
    length divided by 4 (there is no tokenizer here). Output defaults to a
    short JSON line per pair, not the 4096 token cap. None when the model
    has no list price — never a fake $0 for an unknown model."""
    from llm_pricing import estimate_usd
    n = max(0, int(n_pairs or 0))
    in_tok = (len(prompt or '') // 4) if prompt else 0
    out_tok = (40 * n) if output_tokens is None else int(output_tokens)
    return estimate_usd(model, in_tok, out_tok)


def judge(pairs, emails, client, model, user_id=None, roster=None) -> List[dict]:
    """ONE model call over ``pairs`` (from ``candidates``). Returns one dict
    per pair, in order: ``{'verdict': 'same'|'prep'|'different'|'unsure',
    'quote': str}``. A pair the model skipped, a SAME or PREP whose quote is
    not found in what the judge was shown, or a PREP on anything but an
    event-with-to-do pair, is ``unsure``. Raises on a failed
    call or an unreadable answer; the caller treats that as "fold nothing"."""
    import oneshot_digest as od
    prompt, hays = assemble_prompt(pairs, emails, roster)
    resp = od._messages_create(
        client, **od._oneshot_create_kwargs(model, prompt, max_tokens=4096))
    od._log_oneshot_call(resp, 'same_fact_judge', model, user_id)
    data = od._extract_json(od._response_text(resp))
    items = data.get('pairs') if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise ValueError('same-fact judge: unreadable answer')
    out = [{'verdict': 'unsure', 'quote': ''} for _ in pairs]
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            n = int(item.get('n'))
        except (TypeError, ValueError):
            continue
        if not (1 <= n <= len(pairs)):
            continue
        verdict = str(item.get('verdict') or '').strip().lower()
        if verdict not in ('same', 'prep', 'different', 'unsure'):
            continue
        quote = str(item.get('quote') or '').strip()
        verdict = _checked(pairs[n - 1], verdict, quote, hays[n - 1])
        out[n - 1] = {'verdict': verdict,
                      'quote': quote if verdict in ('same', 'prep') else ''}
    return out


def _checked(pair, verdict, quote, hay) -> str:
    """The code's checks on one verdict, run on a fresh answer AND on a
    remembered one: a PREP is only for an event with a to-do; a SAME or PREP
    needs a quote found in the evidence; a SAME on two clocks needs wording
    that one replaced the other. Anything that fails is ``unsure``."""
    import oneshot_digest as od
    import row_hygiene as rh
    kind, row_a, row_b = pair
    if verdict == 'prep' and kind != 'cross':
        return 'unsure'                  # only an event with a to-do has a prep
    if verdict in ('same', 'prep') and not od._quote_verified(quote, hay):
        return 'unsure'
    if verdict == 'same':
        # Two clocks are two sessions unless a row's own detail, its
        # sender's subject or its source email says one replaced the
        # other. A quote proves the judge read something, not that two
        # clocks are one session.
        ca, cb = rh.row_clock(row_a), rh.row_clock(row_b)
        if ca and cb and ca != cb and not _clock_supersession(hay, ca, cb):
            print('[same-fact] two clocks, no change wording: kept both '
                  f'({_title(row_a, "action" if kind == "action" else "event")[:60]!r})')
            return 'unsure'
    return verdict


# ---------------------------------------------------------------------------
# Folding
# ---------------------------------------------------------------------------

def _survivor(kind, a, b, kid_names, org_names):
    """(survivor, twin): curated first, then the fuller title, then the row
    with more to say. A curated row is never the twin of an uncurated one."""
    import row_hygiene as rh
    ca, cb = rh.is_curated(a), rh.is_curated(b)
    if ca != cb:
        return (a, b) if ca else (b, a)
    sa = rh._specificity(a, kind, kid_names, org_names)
    sb = rh._specificity(b, kind, kid_names, org_names)
    if sa != sb:
        return (a, b) if sa > sb else (b, a)
    da, db_ = len(str(a.get('description') or '')), len(str(b.get('description') or ''))
    return (a, b) if da >= db_ else (b, a)


def _merge(survivor, twin, kind, org_names=None) -> None:
    """Give the survivor what only the twin said. Whitelisted fields only,
    never an id: the twin keeps its own stored row (it is hidden, not
    deleted), and two rows must never share one."""
    for field in ('location', 'time', 'end_time'):
        if not survivor.get(field) and twin.get(field):
            survivor[field] = twin[field]
    # Measurement only (row_origin.py): the survivor keeps its origin and
    # records the twin's.
    import row_origin
    row_origin.merge_origin(survivor, twin)
    day = 'date' if kind == 'event' else 'deadline'
    if not survivor.get(day) and twin.get(day):
        survivor[day] = twin[day]
    import row_hygiene as rh
    merged = rh.merge_detail(survivor, twin, kind)
    if merged != str(survivor.get('description') or '').strip():
        survivor['description'] = merged
    if not (survivor.get('gmail_id') or survivor.get('source_email_id')):
        for field in ('gmail_id', 'source_email_id', 'source_subject',
                      'source_sender'):
            if twin.get(field):
                survivor[field] = twin[field]
    if (day == 'date' and rh.row_date(survivor, kind) == rh.row_date(twin, kind)
            and rh.row_date(survivor, kind) and not survivor.get('end_date')
            and twin.get('end_date')):
        survivor['end_date'] = twin['end_date']
    if org_names is not None and rh.schoolwide_for_several_kids(
            survivor, kind, org_names):
        # A whole-school row at a school several registered kids attend
        # stays everyone's: no single kid is pinned on it.
        pass
    else:
        if not rh.row_kid(survivor) and rh.row_kid(twin):
            survivor['child'] = rh.row_kid(twin)
        rh.carry_kid_evidence(survivor, twin)
    if twin.get('_editorial_layer') == 'must_know':
        survivor['_editorial_layer'] = 'must_know'


def _hide_twin(parsed, kind, survivor, twin, quote, merge_kind=None,
               org_names=None) -> bool:
    """Hide ``twin`` (Hidden footer, stored hidden) in favour of
    ``survivor``, which first takes whatever only the twin said."""
    import oneshot_digest as od
    lst = parsed.get(_kind_key(kind)) or []
    idx = next((i for i, r in enumerate(lst) if r is twin), None)
    if idx is None:
        return False
    _merge(survivor, twin, merge_kind or kind, org_names)
    od._note_folded_store_twin(parsed, kind, twin, survivor, why='judged_same')
    od._one_brain_apply_hide_findings(
        parsed,
        [{'kind': kind, 'idx': idx, 'title': _title(twin, kind),
          'reason': f'same as: {_title(survivor, kind)[:60]}'}],
        'same-fact', REASON)
    if twin.get('_check_hidden'):
        print(f'[same-fact] folded {_title(twin, kind)[:80]!r} into '
              f'{_title(survivor, kind)[:80]!r} ({quote[:60]!r})')
        return True
    return False


_DATED_ASK_RE = re.compile(
    r'(?i)\b(?:send in|turn in|hand in|drop off|upload|pay|sign|submit|rsvp|'
    r'register|reply)\b')


def _is_real_ask(todo) -> bool:
    """A to-do that asks the parent to DO something with a hand-in, a payment
    or a reply: never a gray prep line, which has no Done button and drops
    the deadline. The renderer's own test (todo_cap.is_real_ask), plus the
    dated-ask verbs when the to-do carries its own deadline."""
    try:
        import todo_cap
        if todo_cap.is_real_ask(todo):
            return True
    except Exception:  # noqa: BLE001
        pass
    task = str((todo or {}).get('task') or (todo or {}).get('title') or '')
    return bool(_DATED_ASK_RE.search(task)) and bool(
        str((todo or {}).get('deadline') or '').strip())


def _apply_cross(parsed, event, todo, verdict, kid_names, org_names) -> int:
    """An event beside a to-do the judge read. ``same`` on one day folds the
    event into the to-do (the precedent in row_hygiene.fold_events_into_todos:
    the to-do survives and takes the clock and place); anything else that is
    ``same`` or ``prep`` makes the to-do the event's gray prep line, but only
    a pure prep (bring, wear, pack, dress; no hand-in, payment or reply). A
    to-do due BEFORE the event's day is its own ask and is never prep; a
    to-do the parent was reminded about again keeps its own row."""
    import row_hygiene as rh
    event_day = rh.row_date(event, 'event')
    due = rh.row_date(todo, 'action')
    if due and event_day and due < event_day:
        print(f'[same-fact] kept {_title(todo, "action")[:80]!r}: due '
              f'before {_title(event, "event")[:60]!r} (dated ask)')
        return 0
    if verdict[0] == 'same' and due and due == event_day:
        if rh.is_curated(event):
            return 0
        if todo.get('_asked_again') or _is_real_ask(todo):
            # "Pay the $50 zoo trip fee" due the trip day is its own
            # obligation, not the trip said again: hiding the trip behind it
            # would lose the event. Both rows stay (Astra, PR 633 review).
            print(f'[same-fact] kept {_title(event, "event")[:80]!r}: '
                  f'{_title(todo, "action")[:60]!r} is a real ask, never the '
                  'event said again')
            return 0
        if _hide_twin(parsed, 'event', todo, event, verdict[1],
                      merge_kind='action', org_names=org_names):
            return 1
        return 0
    if todo.get('_asked_again') or rh.is_curated(todo):
        return 0
    if _is_real_ask(todo):
        # "Pay the $50 zoo trip fee" due the trip day restates nothing: it
        # keeps its Done button and its date as its own To do row.
        print(f'[same-fact] kept {_title(todo, "action")[:80]!r}: a real ask '
              'is never a gray line')
        return 0
    todo['related_event_title'] = _title(event, 'event')
    if event_day:
        todo['related_event_date'] = event_day
    todo['_judged_prep'] = True
    print(f'[same-fact] prep line: {_title(todo, "action")[:80]!r} under '
          f'{_title(event, "event")[:80]!r} ({verdict[1][:60]!r})')
    return 0


def _remember(sig, verdict) -> None:
    _CACHE[sig] = verdict
    _CACHE.move_to_end(sig)
    while len(_CACHE) > _CACHE_MAX:
        _CACHE.popitem(last=False)


def apply(parsed, children, emails=None, client=None, model=None,
          user_id=None) -> int:
    """Fold the same-fact twins the word comparator missed. Mutates
    ``parsed`` (twins marked hidden, survivors enriched) and returns how
    many rows were folded. Fail-open: any error returns 0 and the letter is
    exactly as it was."""
    try:
        import oneshot_digest as od
        import row_hygiene as rh
        rows = []
        for kind in ('event', 'action'):
            for row in parsed.get(_kind_key(kind)) or []:
                if isinstance(row, dict):
                    rows.append((kind, row))
        pairs = candidates(rows, children)
        if not pairs:
            return 0
        kid_names, org_names = _roster(children)
        shown = [_pair_block(pair, emails or [], kid_names, org_names)
                 for pair in pairs]
        sigs = [_signature(pair[0], block, hay, user_id)
                for pair, (block, hay) in zip(pairs, shown)]
        verdicts = [None] * len(pairs)
        todo = []
        for i, pair in enumerate(pairs):
            cached = _CACHE.get(sigs[i])
            if cached is not None:
                # A remembered answer still passes the same checks a fresh
                # one does, against the evidence on hand now.
                verdicts[i] = (_checked(pair, cached[0], cached[1],
                                        shown[i][1]), cached[1])
            else:
                todo.append(i)
        asked = 0
        if todo:
            ask = [pairs[i] for i in todo]
            if client is None and not enabled(user_id):
                # Belt and braces: nothing in production builds a judge
                # client while the switch is off, even if called directly.
                return 0
            if client is None:
                from llm_client import make_check_client
                client = make_check_client(timeout=90.0,
                                           purpose='same_fact_judge')
            result = None
            tried = []
            # The cheap model first; if the account does not have it, the
            # checker's own model once. A named model (tests) is the only try.
            for name in ((model,) if model else (judge_model(),
                                                 od.deep_review_model())):
                if name in tried:
                    continue
                tried.append(name)
                try:
                    result = judge(ask, emails or [], client, name,
                                   user_id=user_id, roster=children)
                    break
                except Exception as exc:  # noqa: BLE001
                    print(f'[same-fact] judge call failed on {name} '
                          f'(fail-open): {exc}')
            if result is None:
                return 0
            asked = len(ask)
            for i, verdict in zip(todo, result):
                verdicts[i] = (verdict['verdict'], verdict['quote'])
                _remember(sigs[i], verdicts[i])
        same = sum(1 for v in verdicts if v and v[0] == 'same')
        prep = sum(1 for v in verdicts if v and v[0] == 'prep')
        unsure = sum(1 for v in verdicts if v and v[0] == 'unsure')
        print(f'[same-fact] pairs={len(pairs)} asked={asked} same={same} '
              f'prep={prep} unsure={unsure}')
        folded = 0
        for (kind, a, b), verdict in zip(pairs, verdicts):
            if not verdict or verdict[0] not in ('same', 'prep'):
                continue
            if not (_visible(a) and _visible(b)):
                continue                      # a row already folded this pass
            if kind == 'cross':
                folded += _apply_cross(parsed, a, b, verdict, kid_names, org_names)
                continue
            if verdict[0] != 'same':
                continue
            survivor, twin = _survivor(kind, a, b, kid_names, org_names)
            if rh.is_curated(twin):
                continue
            if _hide_twin(parsed, kind, survivor, twin, verdict[1],
                          org_names=org_names):
                folded += 1
        return folded
    except Exception as exc:  # noqa: BLE001
        print(f'[same-fact] skipped (fail-open): {exc}')
        return 0
