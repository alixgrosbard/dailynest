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
import os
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
meeting, parent social, fundraiser ask); a TRUE duplicate of another item in \
this same email (the SAME event repeated — same name AND the same or an \
adjacent date); or a fragment / non-task that is not concrete enough to act \
on. Two DIFFERENT theme days, classes, or game days are NOT duplicates of \
each other even when they share a format like "(Theme Day Week N)" — keep \
each one.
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


# ----------------------------------------------- duplicate-veto guard (CHANGE 1)
# The critic prompt can tell the AI to DROP "a duplicate of another item in this
# same email". On the Ramapo parent-guide email the AI lumped DISTINCT theme days
# ("Wacky Day", "Superhero Day", "Camouflage Day") as duplicates and dropped them,
# though no other row shares their distinctive day-name token. This deterministic
# guard only HONORS a duplicate-reasoned DROP when SOME OTHER thing in the same
# batch shares a strongly-overlapping distinctive title token. Otherwise it
# DOWNGRADES the drop to KEEP. It only ever turns a DROP into a KEEP; it never
# creates a new drop. Fail-OPEN: any error/ambiguity -> KEEP (no proven sibling).

# Scaffolding tokens that carry no day-identity. Anything left after stripping
# these is the DISTINCTIVE signature we compare on.
_GENERIC_DUP_TOKENS = frozenset({
    'day', 'theme', 'camp', 'the', 'a', 'of', 'and', 'week', 'session',
})
# Leading "Week 5:" / "Week 5 -" / "Week 5 —".
_LEAD_WEEK_RE = re.compile(r'^\s*week\s+\d+\s*[:\-–—]\s*', re.I)
# Parenthetical "(Theme Day Week 8)" / "(Week 5)".
_PAREN_WEEK_RE = re.compile(r'\([^)]*(?:week|theme)[^)]*\)', re.I)
_DUP_TOKEN_RE = re.compile(r'[a-z0-9]+')


def _distinctive_tokens(title):
    """Residual DISTINCTIVE token-set of a title for duplicate comparison.
    Lowercase; drop a leading 'Week N:'/'Week N -'; drop '(... week/theme ...)'
    parentheticals; drop the generic camp/theme-day scaffolding tokens; drop bare
    numbers and single chars. What's left is the day-name / class signature
    (wacky, superhero, camouflage, greenout/green, magic, ...)."""
    s = (title or '').lower()
    s = _PAREN_WEEK_RE.sub(' ', s)
    s = _LEAD_WEEK_RE.sub('', s)
    toks = set()
    for w in _DUP_TOKEN_RE.findall(s):
        if w in _GENERIC_DUP_TOKENS or w.isdigit() or len(w) <= 1:
            continue
        toks.add(w)
    return toks


def _is_duplicate_reason(reason):
    """The AI's drop reason claims a duplicate (case-insensitive 'duplicate'/
    'dup')."""
    r = (reason or '').lower()
    return 'duplicate' in r or 'dup' in r


def _duplicate_sibling_exists(idx, things):
    """True iff SOME OTHER thing in ``things`` shares a distinctive title token
    with ``things[idx]``. Fail-OPEN: empty signature or any error -> False
    (treated as "no proven duplicate" so the drop is downgraded to KEEP)."""
    try:
        target = _distinctive_tokens((things[idx] or {}).get('title'))
        if not target:
            return False
        for j, other in enumerate(things):
            if j == idx or not isinstance(other, dict):
                continue
            if target & _distinctive_tokens(other.get('title')):
                return True
        return False
    except Exception:                       # noqa: BLE001 — fail-open: no dup
        return False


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
            # Duplicate-veto guard: only honor a duplicate-reasoned DROP when
            # another thing in this batch shares a distinctive title token.
            # Otherwise a DISTINCT theme day was wrongly lumped as a dup ->
            # downgrade DROP to KEEP (fall through to the keep/demote path).
            if _is_duplicate_reason(reason) and not _duplicate_sibling_exists(
                    i, survivors):
                pass
            else:
                rejected.append(t)
                reasons[id(t)] = (f'critic_drop:{reason}' if reason
                                  else 'critic_drop')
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


# ============================================ subject + headline review
# Founder directive 2026-06-13: "ensure review of subject line and headline
# for now." The subject + hero headline are the most visible strings and
# drive opens, so a SHORT dedicated AI check verifies they actually name
# something present in the digest, on the right day, with no stale relative
# words / garble / em-dash / misleading claim. Wired as a PRE-SEND check
# (cheap, one short call) gated founder-first.

# Founder + radar preview test bed — the first accounts whose subject is
# AI-reviewed before send (don't review every customer's subject on the lone
# worker yet — cost/latency; prove founder-first).
_SUBJECT_REVIEW_FOUNDER = 'alixgrosbard@gmail.com'


def _subject_review_allowlist() -> frozenset:
    emails = {_SUBJECT_REVIEW_FOUNDER}
    try:
        from preview_allowlist import PREVIEW_ALLOWLIST
        emails |= set(PREVIEW_ALLOWLIST)
    except Exception:                       # noqa: BLE001 — shrink to founder
        pass
    return frozenset(e.lower().strip() for e in emails)


def subject_review_enabled(user_email) -> bool:
    """Founder-first gate + kill switch, read at CALL time (Render env-var
    flip takes effect on the next digest run). CRITIC_SUBJECT_REVIEW_ENABLED
    in 0/false/no/off forces OFF for everyone; otherwise allowlisted emails
    only (founder + preview cohort)."""
    v = (os.environ.get('CRITIC_SUBJECT_REVIEW_ENABLED') or '').strip().lower()
    if v in ('0', 'false', 'no', 'off'):
        return False
    return (user_email or '').lower().strip() in _subject_review_allowlist()


_SH_PROMPT_TEMPLATE = """You are the final sanity check on a parenting digest's \
SUBJECT line and opening HEADLINE before it is emailed. These two strings are \
the most visible part of the email and drive whether the parent opens it, so \
they MUST be accurate and clean.

TODAY: {today}

SUBJECT: {subject}
HEADLINE: {headline}

The digest's actual top items (title + date):
{items}{context_note}

Check the SUBJECT and the HEADLINE for:
- ACCURACY: does it name something that is genuinely IN the digest above, on \
the RIGHT day relative to TODAY? (A subject that names an item not present, or \
puts a real item on the wrong day, is wrong.)
- STALE RELATIVE WORDS: "yesterday", a past day name, or any time word that no \
longer matches TODAY.
- GARBLE: raw HTML entities (&rarr;, &#x27;), mangled names ("Charlie,louie"), \
broken/cut-off text.
- EM-DASH: an em-dash (the long dash) anywhere — the house style forbids it.
- MISLEADING: overstating or implying something the digest does not contain.

Be CONSERVATIVE: only flag a clear problem. A plain, accurate subject/headline \
is OK even if it is not exciting.

If you flag the SUBJECT and a clearly-better correction exists, put it in \
suggested_subject (same shape: lead item + when + "+ N more" if applicable; \
plain text, no em-dash). Same for the HEADLINE in suggested_headline. Omit a \
suggestion (use null) when the original is fine or you are unsure.

Return ONLY this JSON, no commentary:
{{"subject_ok": true|false, "headline_ok": true|false, \
"issues": ["short phrase", ...], \
"suggested_subject": "..."|null, "suggested_headline": "..."|null}}"""


def _sh_item_line(it):
    if not isinstance(it, dict):
        return f"- {str(it)}"
    title = str(it.get('title') or it.get('task') or '').strip()
    date = it.get('date') or it.get('start_time') or it.get('deadline') or 'none'
    return f"- {title!r} ({str(date)[:10]})"


def build_subject_headline_prompt(subject, headline, top_items, today=None,
                                  digest_context=None):
    """Build the AI prompt for the pre-send subject/headline review.

    digest_context: optional one-sentence description of the digest's layout
    state, injected after the items list so the model understands intentional
    copy choices (e.g. 'Today's clear' when today is empty but tomorrow has
    items). Pass None (the default) to omit.
    """
    today = today or datetime.date.today().isoformat()
    lines = [_sh_item_line(it) for it in (top_items or [])][:12] or ['- (none)']
    context_note = (f"\n\nDIGEST CONTEXT: {digest_context}"
                    if digest_context else "")
    return _SH_PROMPT_TEMPLATE.format(
        today=today,
        subject=(subject or '(empty)'),
        headline=(headline or '(empty)'),
        items='\n'.join(lines),
        context_note=context_note,
    )


def _ship_original():
    return {'subject_ok': True, 'headline_ok': True, 'issues': [],
            'suggested_subject': None, 'suggested_headline': None,
            'error': None}


def review_subject_headline(subject, headline, top_items, llm_call,
                            today=None, digest_context=None):
    """AI sanity-check the digest SUBJECT + HEADLINE against the real top
    items. Returns
        {'subject_ok', 'headline_ok', 'issues', 'suggested_subject',
         'suggested_headline', 'error'}.

    digest_context: passed through to build_subject_headline_prompt to
    provide layout-state context to the model (see that function's docstring).

    Fail-open: llm_call None / crash / garbage -> ship the original (both
    ok=True, no issues, no suggestions; 'error' set on a real failure).
    Never raises."""
    if llm_call is None:
        return _ship_original()
    try:
        prompt = build_subject_headline_prompt(subject, headline, top_items,
                                               today=today,
                                               digest_context=digest_context)
        raw = llm_call(prompt)
    except Exception as e:                  # noqa: BLE001 — never block a send
        print(f"[subject-review] call failed (shipping original): {e}")
        out = _ship_original()
        out['error'] = str(e)
        return out

    m = _JSON_BLOB_RE.search(raw or '') if isinstance(raw, str) else None
    if not m:
        out = _ship_original()
        out['error'] = 'no_json_in_response'
        return out
    try:
        data = json.loads(m.group(0))
    except (ValueError, TypeError) as e:
        out = _ship_original()
        out['error'] = f'json_parse_failed: {e}'
        return out
    if not isinstance(data, dict):
        out = _ship_original()
        out['error'] = 'not_an_object'
        return out

    def _flag(v):
        # Default to OK (ship) unless the model EXPLICITLY says not ok.
        return v is not False
    issues = [str(i).strip() for i in (data.get('issues') or [])
              if str(i).strip()]
    sub_sugg = data.get('suggested_subject')
    head_sugg = data.get('suggested_headline')
    return {
        'subject_ok': _flag(data.get('subject_ok')),
        'headline_ok': _flag(data.get('headline_ok')),
        'issues': issues,
        'suggested_subject': (str(sub_sugg).strip() if sub_sugg else None),
        'suggested_headline': (str(head_sugg).strip() if head_sugg else None),
        'error': None,
    }


def build_subject_review_llm_call(model=CRITIC_MODEL, timeout=30.0):
    """Production llm_call for the subject/headline review — a SHORT, cheap
    call (max_tokens small). Same client-builder pattern as
    build_critic_llm_call; returns None when the client can't be built so the
    caller fails open to shipping the original."""
    try:
        import anthropic
        client = anthropic.Anthropic(timeout=timeout)
    except Exception as e:                  # noqa: BLE001 — ship-original fallback
        print(f"[subject-review] llm client unavailable: {e}")
        return None

    def _call(prompt):
        resp = client.messages.create(
            model=model, max_tokens=400, temperature=0,
            messages=[{'role': 'user', 'content': prompt}],
        )
        try:
            from claude_usage import log as _ulog
            _ulog(resp, caller='radar_critic_subject', model=model)
        except Exception:                   # noqa: BLE001 — best effort
            pass
        return resp.content[0].text

    return _call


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
