"""radar_critic — the UPSTREAM per-item AI critic for the Radar engine.

A second AI pass that judges each extracted "thing" (radar_extract shape)
BEFORE it's resolved into the radar store. This is the upstream REPLACEMENT for
the downstream keyword patches (the ToS filter, festival guard, attribution /
grounding guards): instead of compensating after the fact, the critic catches
the mistake at the source — the founder authorized the extra AI cost.

Contract (mirrors radar_resolver's injected-llm pattern: hermetic tests, the
caller injects ``llm_call(prompt) -> str``):

    review_things(things, source_meta, roster, llm_call=None)
        -> {'kept': [...], 'rejected': [...], 'reasons': {id(thing): str},
            'errors': int}

For EACH thing the critic returns a verdict — KEEP, DROP, or DEMOTE_DATELESS —
with a confidence and a one-phrase reason. The pipeline, in order:

  1. DETERMINISTIC FLOOR (always, even with llm_call=None): the existing
     family_filters guards (legal/ToS boilerplate, entertainment-festival
     noise) run first. A thing they flag is REJECTED without spending an AI
     verdict on it (cost saver). The critic AUGMENTS the guards, never
     replaces them.
  2. AI CRITIC on the survivors: ONE batched call per document (IDs in/out,
     opaque handles — never rewrites content). DROP and DEMOTE verdicts are
     only acted on at confidence >= CONFIDENCE_FLOOR. When unsure -> KEEP
     (the strict gate + deterministic guards are the backstop; the critic
     should reduce load, never silently drop borderline items).
  3. RECEIPT CROSS-CHECK: a DEMOTE_DATELESS verdict OR a failed date_reader
     span-validation turns the thing dateless (date/time/end_date nulled,
     kind='dateless'). NEVER invents a date. A KEEP with a good receipt stays
     dated.

Fail-open everywhere: if the critic call fails or returns garbage, KEEP
everything — never block extraction on a critic failure.

Spec authority: docs/superpowers/specs/2026-06-10-radar-architecture-design.md
(Stage 2 — Understand; the per-item critic is the upstream quality gate).
"""

from __future__ import annotations

import datetime
import json
import re
from email.utils import parsedate_to_datetime

import date_reader

CRITIC_MODEL = 'claude-sonnet-4-6'
CONFIDENCE_FLOOR = 0.8          # only ACT on DROP/DEMOTE at/above this
BODY_CAP = 12000                # mirrors radar_extract.BODY_CAP
KEEP, DROP, DEMOTE = 'KEEP', 'DROP', 'DEMOTE_DATELESS'
_VALID_VERDICTS = (KEEP, DROP, DEMOTE)

_ISO_DAY_RE = re.compile(r'^\d{4}-\d{2}-\d{2}')
_JSON_BLOB_RE = re.compile(r'\{.*\}', re.S)


# --------------------------------------------------------------- the prompt

_PROMPT_TEMPLATE = """You are the quality check on a parenting-digest extractor. \
Another system already pulled the items below out of one email. Your job is to \
decide, for EACH item, whether it is a real thing a parent needs to act on or \
know about for THEIR child.

TODAY: {today}
FROM: {sender}
SUBJECT: {subject}
KIDS IN THIS FAMILY:
{roster}

For each item return a verdict:
- DROP if it is: legal / terms-of-service / privacy boilerplate; an \
ad, marketing, promotion, sale, or festival/ticketing promo; an adult-only or \
general-community event with no tie to this family's child (gala, board \
meeting, parent social, fundraiser ask); a duplicate of another item in this \
same email; or a fragment / non-task that is not concrete enough to act on.
- DEMOTE_DATELESS if the item is REAL and worth keeping, but the date it \
claims is NOT actually stated in this email (a guessed or inferred date). The \
item stays; only its date is removed.
- KEEP otherwise — anything that genuinely concerns this family's child.

Be CONSERVATIVE. When you are unsure, KEEP (and use a low confidence). It is \
far worse to drop a real item than to keep a borderline one. Only return DROP \
or DEMOTE_DATELESS with high confidence when you are sure.

Give each verdict a confidence from 0.0 to 1.0 and a SHORT one-phrase reason.

ITEMS:
{items}

Return ONLY this JSON, no commentary:
{{"verdicts": [{{"id": "t0", "verdict": "KEEP"|"DROP"|"DEMOTE_DATELESS", \
"confidence": 0.0, "reason": "short phrase"}}]}}
Include every id. If you cannot judge an item, KEEP it at low confidence."""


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


def _item_line(handle, thing):
    """One compact ID-keyed line for the prompt. IDs in/out — the model never
    rewrites content, it only references handles."""
    title = str(thing.get('title') or '').strip()
    kind = thing.get('kind') or 'dateless'
    date = thing.get('date') or 'none'
    kids = ', '.join(str(k) for k in (thing.get('kids') or [])) or 'unknown'
    aud = thing.get('audience') or 'kid'
    span = thing.get('span')
    span_note = f" date-span={span!r}" if (thing.get('date') and span) else ''
    return (f"{handle}. title={title!r} kind={kind} date={date} "
            f"kids=[{kids}] audience={aud}{span_note}")


def build_critic_prompt(things, source_meta, roster, today=None):
    """The critic prompt for one document's batch of things. IDs are
    positional handles (t0, t1, ...) into the passed list."""
    today = today or datetime.date.today().isoformat()
    meta = source_meta or {}
    lines = [_item_line(f't{i}', t) for i, t in enumerate(things)]
    return _PROMPT_TEMPLATE.format(
        today=today,
        sender=meta.get('sender') or '(unknown)',
        subject=meta.get('subject') or '(no subject)',
        roster=_roster_lines(roster),
        items='\n'.join(lines),
    )


# ------------------------------------------------------------- response parse

def _parse_verdicts(raw, n):
    """Parse the critic response into {handle: (verdict, confidence, reason)}.
    Tolerant of fences/prose. Returns (map, error). Garbage -> ({}, reason)."""
    if not raw or not isinstance(raw, str):
        return {}, 'empty_response'
    m = _JSON_BLOB_RE.search(raw)
    if not m:
        return {}, 'no_json_in_response'
    try:
        data = json.loads(m.group(0))
    except (ValueError, TypeError) as e:
        return {}, f'json_parse_failed: {e}'
    if not isinstance(data, dict):
        return {}, 'not_an_object'
    out = {}
    for v in (data.get('verdicts') or []):
        if not isinstance(v, dict):
            continue
        hid = str(v.get('id') or '').strip()
        verdict = str(v.get('verdict') or '').strip().upper()
        if verdict not in _VALID_VERDICTS:
            verdict = KEEP        # garbled verdict -> conservative KEEP
        try:
            conf = float(v.get('confidence'))
        except (TypeError, ValueError):
            conf = 0.0
        reason = str(v.get('reason') or '').strip()
        if hid:
            out[hid] = (verdict, conf, reason)
    return out, None


# ----------------------------------------------------------- receipt check

def _day_of(value):
    if not value:
        return None
    s = str(value).strip()[:10]
    return s if _ISO_DAY_RE.match(s) else None


def _anchor_from_meta(source_meta, today=None):
    raw = (source_meta or {}).get('date')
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


def _receipt_proves_date(span, day, source_text, anchor):
    """Does the verbatim ``span`` appear in the source AND resolve (via
    date_reader, anchored to the email's send date) to ``day``? The same
    generous-format / strict-never-invent backstop radar_extract uses, kept
    self-contained so the critic doesn't depend on extract internals."""
    if not span or not day:
        return False
    sq = ' '.join(str(span or '').lower().split())
    src_sq = ' '.join(str(source_text or '').lower().split())
    if not sq or sq not in src_sq:
        return False
    hits = date_reader.find_dates(span, anchor=anchor)
    if any(h.get('date') == day for h in hits):
        return True
    rng = date_reader.parse_range(span, anchor=anchor)
    if rng and day in rng:
        return True
    iso = date_reader.to_iso(span, anchor=anchor)
    return bool(iso and iso[:10] == day)


def _demote_dateless(thing):
    """Return a copy of ``thing`` with its date stripped (kind='dateless').
    Never invents; the title/details/kids survive untouched."""
    out = dict(thing)
    out['date'] = None
    out['time'] = None
    out['end_date'] = None
    out['kind'] = 'dateless'
    return out


# --------------------------------------------------------------- deterministic

def _deterministic_reject(thing):
    """Reason string when the family_filters floor flags this thing, else None.
    Guarded so a family_filters import problem can never take the critic down
    (fail-open: not flagged)."""
    try:
        from family_filters import (is_entertainment_festival_noise,
                                     is_legal_boilerplate_task)
    except Exception:                       # noqa: BLE001 — fail-open
        return None
    title = str(thing.get('title') or '')
    try:
        if is_legal_boilerplate_task(title):
            return 'legal_boilerplate'
    except Exception:                       # noqa: BLE001
        pass
    try:
        detail_texts = ' '.join(
            str(d.get('text') if isinstance(d, dict) else d or '')
            for d in (thing.get('details') or []))
        if is_entertainment_festival_noise(title, detail_texts):
            return 'festival'
    except Exception:                       # noqa: BLE001
        pass
    return None


# --------------------------------------------------------------- public API

def review_things(things, source_meta, roster, llm_call=None, today=None):
    """Judge a document's extracted things. Returns
    {'kept', 'rejected', 'reasons', 'errors'}:

      * ``kept``    — things to resolve (possibly date-demoted in place).
      * ``rejected``— things to store dismissed (status_reason='critic_drop:<r>'
                      or 'legal_boilerplate'/'festival' for the floor).
      * ``reasons`` — {id(thing): reason} for every kept-demoted + rejected.
      * ``errors``  — count of critic-call / parse failures (fail-open: KEEP).

    Deterministic floor first (no AI spend on guard-flagged things), then ONE
    batched AI call over the survivors. Never raises."""
    things = list(things or [])
    kept, rejected, reasons = [], [], {}
    errors = 0

    # 1. Deterministic floor — always, even with llm_call=None.
    survivors = []
    for t in things:
        if not isinstance(t, dict):
            kept.append(t)             # nothing to judge -> keep
            continue
        floor = _deterministic_reject(t)
        if floor:
            rejected.append(t)
            reasons[id(t)] = floor
        else:
            survivors.append(t)

    # 2/3. AI critic + receipt cross-check on the survivors.
    if llm_call is None:
        kept.extend(survivors)
        return {'kept': kept, 'rejected': rejected, 'reasons': reasons,
                'errors': errors}

    anchor = _anchor_from_meta(source_meta, today=today)
    source_text = str((source_meta or {}).get('body') or '')[:BODY_CAP]

    verdicts = {}
    if survivors:
        try:
            prompt = build_critic_prompt(survivors, source_meta, roster,
                                         today=today)
            raw = llm_call(prompt)
            verdicts, err = _parse_verdicts(raw, len(survivors))
            if err:
                errors += 1
                verdicts = {}        # fail-open: KEEP all survivors
        except Exception as e:       # noqa: BLE001 — never block extraction
            errors += 1
            print(f"[radar-critic] critic call failed (keeping all): {e}")
            verdicts = {}

    for i, t in enumerate(survivors):
        verdict, conf, reason = verdicts.get(f't{i}', (KEEP, 0.0, ''))
        act = conf >= CONFIDENCE_FLOOR

        if verdict == DROP and act:
            rejected.append(t)
            reasons[id(t)] = f'critic_drop:{reason}' if reason else 'critic_drop'
            continue

        demote = (verdict == DEMOTE and act)
        # Receipt cross-check: an acted-on KEEP whose claimed date isn't
        # grounded in the source is demoted too (never invent a date). ONLY
        # when there is a non-empty source body to check against — radar_extract
        # already validated spans against the real body upstream, so an absent
        # body here means "can't disprove" -> KEEP the date (conservative; no
        # double-jeopardy demote when the critic ran without the body).
        if not demote and t.get('date') and source_text:
            if not _receipt_proves_date(t.get('span'), _day_of(t.get('date')),
                                        source_text, anchor):
                demote = True
                if not reason:
                    reason = 'date not grounded in source'

        if demote and t.get('date'):
            dt = _demote_dateless(t)
            kept.append(dt)
            reasons[id(dt)] = (f'critic_demote:{reason}' if reason
                               else 'critic_demote')
        else:
            kept.append(t)

    return {'kept': kept, 'rejected': rejected, 'reasons': reasons,
            'errors': errors}


def summarize(result):
    """Roll a review_things result (or several, merged) into the resolve-summary
    counts. Demoted-but-kept things are counted as both kept and demoted."""
    result = result or {}
    rejected = result.get('rejected') or []
    kept = result.get('kept') or []
    reasons = result.get('reasons') or {}
    demoted = sum(1 for t in kept
                  if str(reasons.get(id(t), '')).startswith('critic_demote'))
    return {
        'critic_dropped': len(rejected),
        'critic_demoted': demoted,
        'critic_kept': len(kept),
        'critic_errors': int(result.get('errors') or 0),
    }


# --------------------------------------------------------------- production

def build_critic_llm_call(model=CRITIC_MODEL, timeout=60.0):
    """Production llm_call(prompt)->text — same client builder pattern as
    radar_extract.build_llm_call / radar_preview.build_resolver_llm_call.
    Dedicated client, temperature 0, anthropic imported inside (hermetic tests
    never touch the SDK), usage logged best-effort. Returns None when the
    client can't be built so the caller can fall back to the deterministic
    floor only."""
    try:
        import anthropic
        client = anthropic.Anthropic(timeout=timeout)
    except Exception as e:                  # noqa: BLE001 — floor-only fallback
        print(f"[radar-critic] llm client unavailable "
              f"(deterministic floor only): {e}")
        return None

    def _call(prompt):
        resp = client.messages.create(
            model=model, max_tokens=2000, temperature=0,
            messages=[{'role': 'user', 'content': prompt}],
        )
        try:
            from claude_usage import log as _ulog
            _ulog(resp, caller='radar_critic', model=model)
        except Exception:                   # noqa: BLE001 — best effort
            pass
        return resp.content[0].text

    return _call
