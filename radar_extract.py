"""radar_extract — Stage 2 (Understand) of the Radar rebuild. SHADOW-ONLY.

One Claude call per source document emitting the SINGLE item shape:

    {"things": [{title, kind: dated|deadline|dateless, date, time, end_date,
                 kids[], audience, org, location,
                 details: [{text, span}], rsvp: {required, by, span}|null,
                 span}]}

ONE thing per real-world thing. Restatements / logistics / instructions are
``details`` on the thing, never separate things; a party's RSVP is a property
of the party, not a sibling. Every date carries a verbatim ``span`` receipt;
spans are mechanically verified against the source text (date_reader is the
backstop parser) and a thing whose receipt fails is demoted to dateless —
NEVER dropped.

This replaces ~70% of this week's defect classes at the source (one email ->
16 rows, RSVP-titled events, event/deadline double-emission, missing org
context, date pile-ups) instead of compensating downstream.

NOT wired into production: consumed only by radar_extract_shadow (the shadow
harness + admin endpoint) and the eval runner's advisory extract_v2 column.

Spec authority: docs/superpowers/specs/2026-06-10-radar-architecture-design.md
(Stage 2 — Understand). Founder framing: "read emails, decide what is
kid-related, summarize them by date."

Pure of Flask and (except build_llm_call) the Anthropic SDK: the caller
injects ``llm_call(prompt) -> str`` so tests stay hermetic — same pattern as
radar_resolver / semantic_reconciliation.
"""

from __future__ import annotations

import datetime
import json
import re
from email.utils import parsedate_to_datetime

import date_reader
from logistics_grouping import _RSVP_IMPERATIVE_LEAD, _normalize_quotes, event_key

EXTRACT_MODEL = 'claude-sonnet-4-6'
BODY_CAP = 12000          # chars of body per call — bounds cost, keeps focus
KINDS = ('dated', 'deadline', 'dateless')

_ISO_DAY_RE = re.compile(r'^\d{4}-\d{2}-\d{2}')
_JSON_BLOB_RE = re.compile(r'\{.*\}', re.S)


# ------------------------------------------------------------------ the prompt

_PROMPT_TEMPLATE = """You are reading one email for a busy parent. Read it, decide what in it concerns their kids, and summarize it by date.

TODAY: {today}
EMAIL SENT: {sent} (anchor for relative dates like "tomorrow" or "this Friday" — never anchor to today)
FROM: {sender}
SUBJECT: {subject}
KIDS IN THIS FAMILY:
{roster}

THE ONE RULE — one entry per real-world thing:
- A party invitation with an arrival time, a dress code, a no-siblings note and an RSVP is ONE thing. The instructions/restatements go in its "details"; the RSVP is its "rsvp" property. Never emit them as separate things, and never emit a separate deadline for an RSVP that belongs to an event in this email.
- A newsletter listing 10 different events is 10 things. Never collapse distinct things.
- Title the thing itself ("Owen's birthday party"), never the chore about it ("RSVP for Owen's party").

DETAILS — short notes, not prose:
- Each detail is a SHORT NOTE of about 12 words or fewer ("Drop off at PE Center entrance by 1:45 PM"), never a full sentence copied verbatim unless it is already that short.
- Split compound instructions into separate short details.

DATES — receipts required:
- Every date you output (date, end_date, rsvp.by) MUST carry a "span": the verbatim text from this email you read the date from. Copy it exactly.
- If the email states no date for a thing, kind is "dateless" and date is null. NEVER guess, infer, or borrow a date from another item.
- kind: "dated" = it happens on a date; "deadline" = something is due by a date; "dateless" = no date stated.

KIDS & AUDIENCE:
- "kids": which registered kids (exact names above) this concerns, judging by school/camp/grade context. Empty list if you can't tell.
- Clearly adult/community-only items (galas, parent socials, board meetings, fundraiser asks with no kid involvement): kids [] and audience "adult".

ALWAYS capture "org": the school / camp / studio / practice / organization behind this email, from the sender or the text.

Skip pure marketing and promotional content entirely. Skip casual parent-to-parent chatter.
Skip legal/terms-of-service text entirely — terms of service, terms and conditions, privacy policies, copyright/trademark/arbitration notices, account-security and carrier-rates boilerplate are NEVER a thing, even when phrased as instructions.

Return ONLY this JSON, no commentary:
{{"things": [{{"title": str, "kind": "dated"|"deadline"|"dateless", "date": "YYYY-MM-DD"|null, "time": "HH:MM"|null, "end_date": "YYYY-MM-DD"|null, "kids": [str], "audience": "kid"|"adult", "org": str|null, "location": str|null, "details": [{{"text": str, "span": str|null}}], "rsvp": {{"required": bool, "by": "YYYY-MM-DD"|null, "span": str|null}}|null, "span": str|null}}]}}
If nothing concerns the kids, return {{"things": []}}.

EMAIL BODY:
{body}"""


def _roster_lines(roster):
    lines = []
    for kid in (roster or []):
        if not isinstance(kid, dict):
            continue
        name = (kid.get('name') or '').strip()
        if not name:
            continue
        bits = []
        for label, key in (('school', 'school'), ('camp', 'camp'),
                           ('grade', 'grade')):
            v = kid.get(key)
            if v:
                bits.append(f"{label} {v}")
        lines.append(f"- {name}" + (f" ({', '.join(bits)})" if bits else ''))
    return '\n'.join(lines) if lines else '- (no kids registered)'


def build_extraction_prompt(doc, roster, today=None):
    """The new extraction prompt — deliberately ~1/4 the length of the
    legacy parser's rule-pile. ``doc`` is {id, sender, subject, date, body}."""
    today = today or datetime.date.today().isoformat()
    body = str(doc.get('body') or '')[:BODY_CAP]
    return _PROMPT_TEMPLATE.format(
        today=today,
        sent=doc.get('date') or '(unknown)',
        sender=doc.get('sender') or '(unknown)',
        subject=doc.get('subject') or '(no subject)',
        roster=_roster_lines(roster),
        body=body,
    )


# ------------------------------------------------------------ response parsing

def _day_of(value):
    if not value:
        return None
    s = str(value).strip()[:10]
    return s if _ISO_DAY_RE.match(s) else None


def _normalize_thing(raw):
    """One raw LLM thing -> the canonical shape, or None when unusable
    (no title). Defensive: defaults every field, coerces detail strings."""
    if not isinstance(raw, dict):
        return None
    title = str(raw.get('title') or '').strip()
    if not title:
        return None
    date = _day_of(raw.get('date'))
    kind = raw.get('kind')
    if kind not in KINDS:
        kind = 'dated' if date else 'dateless'
    if not date and kind in ('dated', 'deadline'):
        kind = 'dateless'
    details = []
    for d in (raw.get('details') or []):
        if isinstance(d, dict) and str(d.get('text') or '').strip():
            details.append({'text': str(d['text']).strip(),
                            'span': (str(d['span']).strip()
                                     if d.get('span') else None)})
        elif isinstance(d, str) and d.strip():
            details.append({'text': d.strip(), 'span': None})
    rsvp = raw.get('rsvp')
    if isinstance(rsvp, dict):
        rsvp = {'required': bool(rsvp.get('required')),
                'by': _day_of(rsvp.get('by')),
                'span': (str(rsvp['span']).strip()
                         if rsvp.get('span') else None)}
    else:
        rsvp = None
    kids = [str(k).strip() for k in (raw.get('kids') or [])
            if str(k or '').strip()]
    audience = 'adult' if raw.get('audience') == 'adult' else 'kid'
    return {
        'title': title,
        'kind': kind,
        'date': date,
        'time': (str(raw['time']).strip() if raw.get('time') else None),
        'end_date': _day_of(raw.get('end_date')),
        'kids': kids,
        'audience': audience,
        'org': (str(raw['org']).strip() if raw.get('org') else None),
        'location': (str(raw['location']).strip()
                     if raw.get('location') else None),
        'details': details,
        'rsvp': rsvp,
        'span': (str(raw['span']).strip() if raw.get('span') else None),
    }


def parse_llm_response(raw):
    """Strict-JSON parse with fence/prose tolerance. Returns
    (things, error). Never raises; garbage -> ([], reason)."""
    if not raw or not isinstance(raw, str):
        return [], 'empty_response'
    m = _JSON_BLOB_RE.search(raw)
    if not m:
        return [], 'no_json_in_response'
    try:
        data = json.loads(m.group(0))
    except (ValueError, TypeError) as e:
        return [], f'json_parse_failed: {e}'
    if not isinstance(data, dict):
        return [], 'not_an_object'
    things = []
    for raw_thing in (data.get('things') or []):
        t = _normalize_thing(raw_thing)
        if t is not None:
            things.append(t)
    return things, None


# ------------------------------------------------------------- span validation

def _squash(s):
    return ' '.join(_normalize_quotes(str(s or '')).lower().split())


def _span_in_text(span, text_squashed):
    sq = _squash(span)
    return bool(sq) and sq in text_squashed


def _span_proves_date(span, day, anchor):
    """Deterministic date-receipt check: does date_reader find ``day`` in the
    verbatim span (anchored to the email's send date)? Backstop parsing —
    GENEROUS about format, STRICT about never inventing."""
    if not span or not day:
        return False
    hits = date_reader.find_dates(span, anchor=anchor)
    if any(h['date'] == day for h in hits):
        return True
    rng = date_reader.parse_range(span, anchor=anchor)
    if rng and day in rng:
        return True
    # Relative phrases ("tomorrow", "this Friday") are legitimate receipts —
    # to_iso resolves them against the email's send date.
    iso = date_reader.to_iso(span, anchor=anchor)
    return bool(iso and iso[:10] == day)


def validate_spans(things, source_text, anchor):
    """The date-receipt rule, enforced mechanically. For every dated field
    (date, end_date, rsvp.by): the span must appear verbatim in the source
    text AND date_reader must resolve that span to the claimed date. A thing
    failing the receipt is DEMOTED to dateless (date/time nulled) — never
    dropped. Returns (things, notes)."""
    text_sq = _squash(source_text)
    notes = []
    out = []
    for t in things:
        t = dict(t)
        if t.get('date'):
            span = t.get('span')
            ok = _span_in_text(span, text_sq) and _span_proves_date(
                span, t['date'], anchor)
            if not ok:
                notes.append({'title': t['title'], 'field': 'date',
                              'claimed': t['date'], 'span': span,
                              'action': 'demoted_dateless'})
                t['date'] = None
                t['time'] = None
                t['end_date'] = None
                t['kind'] = 'dateless'
        if t.get('end_date'):
            span = t.get('span')
            if not (_span_in_text(span, text_sq)
                    and _span_proves_date(span, t['end_date'], anchor)):
                notes.append({'title': t['title'], 'field': 'end_date',
                              'claimed': t['end_date'], 'span': span,
                              'action': 'nulled'})
                t['end_date'] = None
        rsvp = t.get('rsvp')
        if isinstance(rsvp, dict) and rsvp.get('by'):
            span = rsvp.get('span')
            if not (_span_in_text(span, text_sq)
                    and _span_proves_date(span, rsvp['by'], anchor)):
                notes.append({'title': t['title'], 'field': 'rsvp.by',
                              'claimed': rsvp['by'], 'span': span,
                              'action': 'nulled'})
                rsvp = dict(rsvp)
                rsvp['by'] = None
                t['rsvp'] = rsvp
        # Detail spans are provenance hints, not receipts: a bad one is
        # nulled, the detail text always survives.
        details = []
        for d in (t.get('details') or []):
            if d.get('span') and not _span_in_text(d['span'], text_sq):
                d = {'text': d['text'], 'span': None}
            details.append(d)
        t['details'] = details
        out.append(t)
    return out, notes


# -------------------------------------------------------------- RSVP twin fold

def _is_rsvp_shaped(title):
    return bool(_RSVP_IMPERATIVE_LEAD.match(_normalize_quotes(title or '')))


def fold_rsvp_twins(things):
    """Deterministic safety net for the event/deadline double-emission class:
    when the model emits BOTH a dated thing and a separate RSVP-imperative
    deadline naming the SAME honoree (logistics_grouping.event_key — the
    Gabe/Celina over-merge lesson: honoree key must match exactly), fold the
    RSVP into the event's rsvp property. Returns (things, folded_count)."""
    folded = 0
    out = []
    for t in things:
        target = None
        if _is_rsvp_shaped(t.get('title')) and t.get('kind') != 'dated':
            hk = event_key(t.get('title') or '')
            if hk:
                for cand in things:
                    if cand is t:
                        continue
                    if (cand.get('kind') == 'dated'
                            and event_key(cand.get('title') or '') == hk):
                        target = cand
                        break
        if target is None:
            out.append(t)
            continue
        folded += 1
        existing = target.get('rsvp')
        if isinstance(existing, dict) and existing.get('by'):
            continue  # event already carries a dated RSVP — keep it
        target['rsvp'] = {'required': True, 'by': t.get('date'),
                          'span': t.get('span')}
    return out, folded


# ----------------------------------------------------------- extract_document

def _anchor_from_doc(doc, today=None):
    """The email's own send date as the relative-date anchor (rule 2a of the
    legacy parser, carried over). Falls back to today."""
    raw = doc.get('date')
    if raw:
        try:
            return parsedate_to_datetime(str(raw)).date()
        except (ValueError, TypeError):
            iso = _day_of(raw)
            if iso:
                return datetime.date.fromisoformat(iso)
    if today:
        try:
            return datetime.date.fromisoformat(str(today)[:10])
        except ValueError:
            pass
    return datetime.date.today()


def extract_document(doc, roster, llm_call, today=None):
    """ONE Claude call for one source document -> validated things.

    Returns {'things': [...], 'meta': {...}}. Never raises: an LLM failure or
    garbage response yields things=[] and meta.error. Pipeline order:
    prompt -> llm -> parse -> span validation (receipts) -> RSVP twin fold."""
    meta = {
        'doc_id': doc.get('id'),
        'error': None,
        'validation_notes': [],
        'double_emissions_folded': 0,
        'things_raw': 0,
        'dated_things': 0,
        'dated_with_receipt': 0,
        'demoted_dateless': 0,
        'org_things': 0,
        'body_truncated': len(str(doc.get('body') or '')) > BODY_CAP,
    }
    prompt = build_extraction_prompt(doc, roster, today=today)
    try:
        raw = llm_call(prompt)
    except Exception as e:                       # noqa: BLE001 — never raise
        meta['error'] = f'llm_call failed: {e}'
        return {'things': [], 'meta': meta}
    things, err = parse_llm_response(raw)
    if err:
        meta['error'] = err
        return {'things': [], 'meta': meta}
    meta['things_raw'] = len(things)

    anchor = _anchor_from_doc(doc, today=today)
    body = str(doc.get('body') or '')[:BODY_CAP]
    things, notes = validate_spans(things, body, anchor)
    meta['validation_notes'] = notes
    meta['demoted_dateless'] = sum(
        1 for n in notes if n.get('action') == 'demoted_dateless')

    things, folded = fold_rsvp_twins(things)
    meta['double_emissions_folded'] = folded

    meta['dated_things'] = sum(1 for t in things if t.get('date'))
    # Post-validation, every surviving date IS receipted by construction;
    # count it explicitly so the shadow report states it as a measurement.
    meta['dated_with_receipt'] = sum(
        1 for t in things
        if t.get('date') and t.get('span'))
    meta['org_things'] = sum(1 for t in things if t.get('org'))
    return {'things': things, 'meta': meta}


# ----------------------------------------------------------------- production

def build_llm_call(model=EXTRACT_MODEL, timeout=90.0):
    """Production llm_call(prompt)->text. Dedicated client, temperature 0,
    usage logged best-effort — mirrors semantic_reconciliation.build_llm_call.
    Import-inside so hermetic tests never touch the SDK."""
    import anthropic
    client = anthropic.Anthropic(timeout=timeout)

    def _call(prompt):
        resp = client.messages.create(
            model=model, max_tokens=4000, temperature=0,
            messages=[{'role': 'user', 'content': prompt}],
        )
        try:
            from claude_usage import log as _ulog
            _ulog(resp, caller='radar_extract', model=model)
        except Exception:                        # noqa: BLE001 — best effort
            pass
        return resp.content[0].text

    return _call
