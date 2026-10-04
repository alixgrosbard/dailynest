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
only the ones the comparator REFUSED but that are close: same day (or one
undated), kids that agree, clocks that agree or are missing, and a reason to
think they are related (a shared content word, the same source email, the
same registered school). It is never asked about a pair that is already
settled by a hard fact: two clocks, two dates, two named kids, two
different numbers, a canceled event beside a live one.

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

import re
from collections import OrderedDict
from typing import Iterable, List, Optional, Tuple

MAX_PAIRS = 12
EVIDENCE_CHARS = 400
REASON = 'duplicate_fold'

_CACHE_MAX = 500
_CACHE: 'OrderedDict[tuple, tuple]' = OrderedDict()

_GENERIC_TOKENS = frozenset({
    'school', 'class', 'classes', 'day', 'no', 'closed', 'event', 'meeting',
    'program', 'night', 'week', 'session', 'practice', 'game', 'lesson',
    'club', 'team', 'high', 'elementary', 'middle', 'public', 'center'})

_NUMBER_RE = re.compile(r'\d+')
_YEAR_RE = re.compile(r'(?:19|20)\d\d')


def _kind_key(kind: str) -> str:
    return 'events' if kind == 'event' else 'action_items'


def _title(row, kind) -> str:
    import row_hygiene as rh
    return rh.row_title(row, kind)


def _numbers(row, kind) -> set:
    return {n.lstrip('0') or '0' for n in _NUMBER_RE.findall(_title(row, kind))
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


def _near_miss(kind, a, b, kid_names, org_names) -> Optional[int]:
    """None when the pair is settled or unrelated; else a relatedness score
    (higher = more likely the same fact)."""
    import row_hygiene as rh
    if not (_visible(a) and _visible(b)):
        return None
    if rh.is_curated(a) and rh.is_curated(b):
        return None
    if rh.is_published_calendar_row(a) and rh.is_published_calendar_row(b):
        return None
    ta, tb = _title(a, kind), _title(b, kind)
    if not ta or not tb:
        return None
    if rh.are_duplicates(a, b, kind, kid_names, org_names):
        return None                      # settled: the fold already has it
    if rh.status_conflict(ta, tb):
        return None                      # a canceled event beside a live one
    if not rh._kids_compatible(rh.effective_kid(a, kind, kid_names),
                               rh.effective_kid(b, kind, kid_names)):
        return None
    da, db_ = rh.row_date(a, kind), rh.row_date(b, kind)
    if da and db_ and da != db_:
        return None
    ca, cb = rh.row_clock(a), rh.row_clock(b)
    if ca and cb and ca != cb:
        return None                      # two clocks may be two kids' classes
    na, nb = _numbers(a, kind), _numbers(b, kind)
    if na and nb and na != nb:
        return None                      # Game 1 / Game 6, Week 2 / Week 3
    if kind == 'event' and (rh.closure_copy_twin(a, b, kid_names, org_names)
                            or rh.closure_copy_twin(b, a, kid_names, org_names)):
        return None                      # the renderer's own pass folds these
    same_source = bool(rh.source_id(a) and rh.source_id(a) == rh.source_id(b))
    shared = _content_tokens(a, kind, kid_names, org_names) & _content_tokens(
        b, kind, kid_names, org_names)
    school_a = rh._whole_school_of(a, kind, org_names)
    same_school = bool(school_a and school_a == rh._whole_school_of(
        b, kind, org_names))
    if not da and not db_ and not same_source:
        return None                      # two undated rows need a shared email
    if not (same_source or shared or same_school):
        return None
    return 3 * int(same_source) + 2 * len(shared) + int(same_school)


def candidates(rows, roster, cap: int = MAX_PAIRS) -> List[tuple]:
    """Near-miss pairs from ``rows``, a list of ``(kind, row)``, best first.
    Returns ``[(kind, a, b), ...]``, ``a`` before ``b`` in ``rows``."""
    kid_names, org_names = _roster(roster)
    scored = []
    items = [(k, r) for k, r in (rows or []) if isinstance(r, dict)]
    for i, (ka, a) in enumerate(items):
        for kb, b in items[i + 1:]:
            if ka != kb:
                continue
            try:
                score = _near_miss(ka, a, b, kid_names, org_names)
            except Exception:  # noqa: BLE001
                score = None
            if score is not None:
                scored.append((-score, len(scored), (ka, a, b)))
    scored.sort(key=lambda t: (t[0], t[1]))
    return [t[2] for t in scored[:max(0, int(cap))]]


# ---------------------------------------------------------------------------
# The question
# ---------------------------------------------------------------------------

_PROMPT = """You check a family's daily kid briefing before it is sent.

Below are numbered PAIRS of rows from the same briefing. For each pair,
decide whether the two rows are THE SAME THING a parent has to do or be at,
written twice (two emails about it, or one email and the school's calendar,
or the same email worded two ways).

SAME: one event or one task. Both rows would be answered by one action:
the same appointment, the same class, the same day off, the same form.
DIFFERENT: they could be two separate things: two sessions, two kids'
classes, a registration and the event it is for, a form and a payment,
a game and the team party after it, two steps of one process.
UNSURE: you cannot tell from what is shown.

When in doubt answer UNSURE. Showing one line twice is a small cost;
hiding a real thing a family needs is a large one.

For every SAME you must give "quote": a short phrase (at least 6
characters) copied EXACTLY from the rows or evidence below that shows they
are one thing. No quote, no SAME.

Kids: {kids}

PAIRS:
{pairs}

Return STRICT JSON, nothing else:
{{"pairs": [{{"n": <pair number>, "verdict": "same" | "different" | "unsure", "quote": "<exact phrase or empty>"}}]}}"""


def _field(row, *names) -> str:
    for name in names:
        value = row.get(name)
        if value not in (None, ''):
            return str(value)
    return ''


def _row_text(label, row, kind, evidence) -> Tuple[str, List[str]]:
    """The prompt block for one row, and the strings a quote may come from."""
    title = _title(row, kind)
    when = _field(row, 'date', 'deadline')
    parts = [f'{label}: {title}']
    hay = [title]
    meta = []
    if when:
        meta.append(f'day {when[:10]}')
    if _field(row, 'time'):
        meta.append(f'time {_field(row, "time")}')
    if _field(row, 'child', 'child_name'):
        meta.append(f'kid {_field(row, "child", "child_name")}')
    if _field(row, 'location'):
        meta.append(f'place {_field(row, "location")[:80]}')
        hay.append(_field(row, 'location'))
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


def _signature(kind, a, b) -> tuple:
    def one(row):
        return tuple(' '.join(str(row.get(k) or '').casefold().split())
                     for k in ('title', 'task', 'date', 'deadline', 'time',
                               'child', 'location')) + (
            ' '.join(str(row.get('description') or '').casefold().split())[:80],
            str(row.get('gmail_id') or row.get('source_email_id') or ''))
    return (kind,) + tuple(sorted((one(a), one(b))))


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


def judge(pairs, emails, client, model, user_id=None, roster=None) -> List[dict]:
    """ONE model call over ``pairs`` (from ``candidates``). Returns one dict
    per pair, in order: ``{'verdict': 'same'|'different'|'unsure',
    'quote': str}``. A pair the model skipped, or a SAME whose quote is not
    found in what the judge was shown, is ``unsure``. Raises on a failed
    call or an unreadable answer; the caller treats that as "fold nothing"."""
    import oneshot_digest as od
    kid_names, org_names = _roster(roster)
    blocks, hays = [], []
    for n, (kind, a, b) in enumerate(pairs, 1):
        ta, ha = _row_text('A', a, kind, _evidence(a, kind, emails, kid_names, org_names))
        tb, hb = _row_text('B', b, kind, _evidence(b, kind, emails, kid_names, org_names))
        blocks.append(f'PAIR {n} ({"event" if kind == "event" else "to-do"})\n{ta}\n{tb}')
        hays.append(ha + hb)
    kids = ', '.join(kid_names) or '(none on file)'
    prompt = _PROMPT.format(kids=kids, pairs='\n\n'.join(blocks))
    resp = od._messages_create(
        client, **od._oneshot_create_kwargs(model, prompt, max_tokens=2048))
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
        if verdict not in ('same', 'different', 'unsure'):
            continue
        quote = str(item.get('quote') or '').strip()
        if verdict == 'same' and not od._quote_verified(quote, hays[n - 1]):
            verdict = 'unsure'
        out[n - 1] = {'verdict': verdict, 'quote': quote if verdict == 'same' else ''}
    return out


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


def _merge(survivor, twin, kind) -> None:
    """Give the survivor what only the twin said. Whitelisted fields only,
    never an id: the twin keeps its own stored row (it is hidden, not
    deleted), and two rows must never share one."""
    for field in ('location', 'time', 'end_time'):
        if not survivor.get(field) and twin.get(field):
            survivor[field] = twin[field]
    day = 'date' if kind == 'event' else 'deadline'
    if not survivor.get(day) and twin.get(day):
        survivor[day] = twin[day]
    old = str(survivor.get('description') or '').strip()
    new = str(twin.get('description') or '').strip()
    if len(new) > len(old):
        survivor['description'] = twin.get('description')
    if not (survivor.get('gmail_id') or survivor.get('source_email_id')):
        for field in ('gmail_id', 'source_email_id', 'source_subject',
                      'source_sender'):
            if twin.get(field):
                survivor[field] = twin[field]
    import row_hygiene as rh
    if not rh.row_kid(survivor) and rh.row_kid(twin):
        survivor['child'] = rh.row_kid(twin)
    if twin.get('_editorial_layer') == 'must_know':
        survivor['_editorial_layer'] = 'must_know'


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
        verdicts = [None] * len(pairs)
        todo = []
        for i, (kind, a, b) in enumerate(pairs):
            cached = _CACHE.get(_signature(kind, a, b))
            if cached is not None:
                verdicts[i] = cached
            else:
                todo.append(i)
        asked = 0
        if todo:
            ask = [pairs[i] for i in todo]
            if client is None:
                from llm_client import make_check_client
                client = make_check_client(timeout=90.0)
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
                _remember(_signature(*pairs[i]), verdicts[i])
        same = sum(1 for v in verdicts if v and v[0] == 'same')
        unsure = sum(1 for v in verdicts if v and v[0] == 'unsure')
        print(f'[same-fact] pairs={len(pairs)} asked={asked} same={same} '
              f'unsure={unsure}')
        kid_names, org_names = _roster(children)
        folded = 0
        for (kind, a, b), verdict in zip(pairs, verdicts):
            if not verdict or verdict[0] != 'same':
                continue
            if not (_visible(a) and _visible(b)):
                continue                      # a row already folded this pass
            survivor, twin = _survivor(kind, a, b, kid_names, org_names)
            if rh.is_curated(twin):
                continue
            key = _kind_key(kind)
            lst = parsed.get(key) or []
            idx = next((i for i, r in enumerate(lst) if r is twin), None)
            if idx is None:
                continue
            _merge(survivor, twin, kind)
            od._one_brain_apply_hide_findings(
                parsed,
                [{'kind': kind, 'idx': idx, 'title': _title(twin, kind),
                  'reason': f'same as: {_title(survivor, kind)[:60]}'}],
                'same-fact', REASON)
            if twin.get('_check_hidden'):
                folded += 1
                print(f'[same-fact] folded {_title(twin, kind)[:80]!r} into '
                      f'{_title(survivor, kind)[:80]!r} ({verdict[1][:60]!r})')
        return folded
    except Exception as exc:  # noqa: BLE001
        print(f'[same-fact] skipped (fail-open): {exc}')
        return 0
