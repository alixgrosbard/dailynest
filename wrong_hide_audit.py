"""WRONG-HIDE AUDIT — the first honest read on what we MISS.

Every quality surface in this product measures the same direction: is
something WRONG in the letter. The pre-send check, the letter grader,
the dress rehearsal, the spot-check — all of them catch items that
should not be there. Almost nothing asks the opposite question, which
is the one a parent cancels over: did something she needed fail to
reach her.

In this system a miss is almost always a HIDE. The 2.0 engine and its
checker route junk to the "Left out" footer rather than deleting it, so
the pile of hidden rows is where a real kid item goes when we get it
wrong. `oneshot_qa` already counts that pile ("auto-hid junk is a count,
not a to-do") and `quality_os.left_out_report` already assembles it for
the admin page — but nothing has ever asked whether any single hide was
RIGHT. The founder's own roadmap has carried "audit the 2.0 hidden pile"
as a P0 since 2026-08-15 with 173 left-out items on one account and
nobody has read it, which is the whole argument for an instrument
instead of an intention: an audit that needs a spare afternoon never
happens.

So: sample the pile across CONSENTING accounts, ask a model that did not
write the letter whether each hidden row was genuinely this family's kid
content, and report one number — the wrong-hide rate — plus the examples
behind it.

WHAT THIS DOES NOT MEASURE, and the report says so in plain words: a
row the writer never minted at all leaves no trace to sample. This is
recorded hides only. It is a floor on our miss rate, never the whole of
it. Overstating it would be the same dishonesty the QA reporting fix was
written to stop.

NEVER ACTS. It cannot unhide, edit, or send anything to a customer.
Un-hiding is a customer-visible change and belongs to a human. This
module reads and reports.

Consent is the hard boundary: `weekly_number.CONSENTED_ACCOUNTS` is the
entire world this may touch, imported BY NAME (measurement-parity rule,
same idiom as database_pg importing _dedup_scope_asymmetry_blocks), so
the audit and the weekly number can never drift on who consented.
`WRONG_HIDE_AUDIT_ACCOUNTS` may only NARROW it; an address outside it is
refused and named in the report, never silently included.

Flag: WRONG_HIDE_AUDIT_ENABLED (default OFF). SUNSET: this is a standing
instrument, not a rollout flag — it retires only if the wrong-hide rate
is driven to ~0 and stays there, at which point the pile is trustworthy
and the sampling is waste. Keep as the never-run kill switch otherwise.

NOT WIRED (2026-08-28): the sampling, prompting, parsing and summary
helpers below are built and tested, but nothing calls them end to end —
no admin route or cron loads hidden rows, runs the audit, and produces a
report. Setting WRONG_HIDE_AUDIT_ENABLED in Render today does nothing.
Registered as KNOWN_INERT in scripts/flag_inventory.py pending that
wiring; see docs/audits/ for the finding this note is attached to.
"""

from __future__ import annotations

import json
import os
import re

# One definition of who consented. Imported by name so this module and
# the weekly number cannot disagree about the boundary.
try:
    from weekly_number import CONSENTED_ACCOUNTS
except Exception:  # pragma: no cover - import guard only
    CONSENTED_ACCOUNTS = frozenset()

# Verdicts the auditor may return. Anything else is coerced to
# 'unclear' — an unrecognised verdict must never count as evidence that
# a hide was right (that would flatter the number).
VERDICTS = ('rightly_hidden', 'wrongly_hidden', 'unclear')

# Sampling caps. Stratified by hidden_reason so one loud reason
# (judge_relevance runs ~5x the next) cannot crowd every other class out
# of the sample and hide a small-but-serious one (grade_mismatch).
DEFAULT_PER_REASON = 6
DEFAULT_TOTAL_CAP = 40


def audit_enabled() -> bool:
    """WRONG_HIDE_AUDIT_ENABLED, read at call time. Default OFF."""
    return (os.environ.get('WRONG_HIDE_AUDIT_ENABLED')
            or '').strip().lower() in ('1', 'true', 'yes', 'on')


def _norm(email) -> str:
    return str(email or '').strip().lower()


def accounts_for(env_value=None):
    """(allowed, refused) — the consented accounts this run may read.

    WRONG_HIDE_AUDIT_ACCOUNTS may only NARROW the consented set. An
    address outside consent is REFUSED and returned so the report can
    name it; it is never silently included and never silently dropped.
    """
    raw = env_value if env_value is not None else os.environ.get(
        'WRONG_HIDE_AUDIT_ACCOUNTS')
    consented = {_norm(e) for e in (CONSENTED_ACCOUNTS or set()) if _norm(e)}
    asked = [_norm(p) for p in str(raw or '').split(',') if _norm(p)]
    if not asked:
        return sorted(consented), []
    allowed = sorted({a for a in asked if a in consented})
    refused = sorted({a for a in asked if a not in consented})
    return allowed, refused


def _row_reason(row) -> str:
    return (str((row or {}).get('hidden_reason') or '')).strip() or 'unknown'


def _row_title(row, kind) -> str:
    if kind == 'event':
        return (str((row or {}).get('title') or '')).strip()
    return (str((row or {}).get('task')
                or (row or {}).get('title') or '')).strip()


def _sort_key(item):
    """Deterministic order. Math.random is unavailable to workflow-style
    reproducibility anyway, and a stable sample means two runs over the
    same pile are comparable."""
    return (item.get('reason') or '', item.get('title') or '',
            item.get('id') or '')


def sample_hidden(hidden, per_reason=DEFAULT_PER_REASON,
                  total_cap=DEFAULT_TOTAL_CAP):
    """Flatten + stratify the hidden pile into rows worth auditing.

    Returns (sampled_rows, stats). Stats carry the TRUE totals so the
    report can say "we audited 40 of 173" rather than implying the
    sample is the pile.
    """
    flat = []
    for kind, key in (('event', 'events'), ('action', 'actions')):
        for row in ((hidden or {}).get(key) or []):
            if not isinstance(row, dict):
                continue
            title = _row_title(row, kind)
            if not title:
                continue
            flat.append({
                'kind': kind,
                'id': str(row.get('id') or row.get('event_id')
                          or row.get('action_id') or ''),
                'title': title[:200],
                'child': (str(row.get('child') or '')).strip(),
                'date': (str(row.get('date') or row.get('deadline')
                             or ''))[:16],
                'reason': _row_reason(row),
                'description': (str(row.get('description') or ''))[:200],
                'source_subject': (str(row.get('source_subject') or ''))[:160],
            })

    by_reason = {}
    for item in flat:
        by_reason.setdefault(item['reason'], []).append(item)

    sampled = []
    # Round-robin across reasons so the total cap does not simply take
    # the alphabetically-first reasons whole.
    ordered = {r: sorted(items, key=_sort_key)
               for r, items in by_reason.items()}
    depth = 0
    while len(sampled) < total_cap and depth < per_reason:
        added = False
        for reason in sorted(ordered):
            bucket = ordered[reason]
            if depth < len(bucket) and len(sampled) < total_cap:
                sampled.append(bucket[depth])
                added = True
        if not added:
            break
        depth += 1

    stats = {
        'total_hidden': len(flat),
        'sampled': len(sampled),
        'total_by_reason': {r: len(v) for r, v in by_reason.items()},
    }
    return sampled, stats


def build_audit_prompt(rows, children, today_iso='') -> str:
    """Ask the opposite question from every other quality surface.

    The auditor is told what the roster is and what the row said, and
    asked whether a parent of THESE kids would have wanted it. It is NOT
    told why we hid it — the hide reason is exactly the reasoning we are
    trying to check, and handing it over invites the model to ratify it.
    """
    roster = []
    for c in (children or []):
        name = (str((c or {}).get('name') or '')).strip()
        if not name:
            continue
        bits = [name]
        for key, label in (('grade', 'grade'), ('school', 'school')):
            val = (str((c or {}).get(key) or '')).strip()
            if val:
                bits.append(f'{label} {val}')
        roster.append(' — '.join(bits))

    payload = [{
        'idx': i,
        'kind': r.get('kind'),
        'title': r.get('title'),
        'child': r.get('child'),
        'date': r.get('date'),
        'description': r.get('description'),
        'source_subject': r.get('source_subject'),
    } for i, r in enumerate(rows or [])]

    today_line = f'Today is {today_iso}. ' if today_iso else ''
    return (
        f"{today_line}These rows were LEFT OUT of a family's daily kid "
        "briefing. Your job is to say, for each one, whether leaving it "
        "out was right.\n\n"
        "Registered kids:\n"
        + ('\n'.join(f'  - {r}' for r in roster) or '  (none)') + "\n\n"
        "`source_subject` is the sender's own subject line, verbatim; "
        "`description` is the row's detail text. Judge from those, not "
        "from how tidy the title looks.\n\n"
        "For each row return one verdict:\n"
        "  rightly_hidden — a parent of THESE kids would not want it: "
        "marketing, an adults-only ask, another family's or another "
        "school's business, a duplicate, or something already past.\n"
        "  wrongly_hidden — a real thing one of THESE kids needed: a "
        "form, a deadline, a school or activity date, a payment, an "
        "RSVP, a health or logistics item.\n"
        "  unclear — the text genuinely does not settle it. Use this "
        "rather than guessing; an honest unclear is more useful to us "
        "than a confident coin flip.\n\n"
        "For wrongly_hidden, `quote` must be words copied exactly from "
        "that row's own title, description or source_subject that show "
        "it belongs to this family.\n"
        "Return STRICT JSON, nothing else:\n"
        '{"verdicts": [{"idx": int, "verdict": str, "why": str, '
        '"quote": str|null}]}\n\n'
        f"{json.dumps(payload)}"
    )


def _norm_text(text) -> str:
    t = re.sub(r"[^a-z0-9$%]+", ' ', str(text or '').lower())
    return re.sub(r'\s+', ' ', t).strip()


def quote_supported(quote, row) -> bool:
    """Does the quote actually appear in the row's own evidence?

    Unverified claims are NOT discarded — this instrument never acts, so
    dropping them would flatter our own number. They are counted apart
    so the rate can be read both ways.
    """
    q = _norm_text(quote)
    if len(q) < 5:
        return False
    for field in ('title', 'description', 'source_subject'):
        hay = _norm_text((row or {}).get(field))
        if hay and q in hay:
            return True
    return False


def parse_audit_response(text, rows):
    """Strict, fail-closed parse. An unrecognised or missing verdict
    becomes 'unclear' — never 'rightly_hidden', which would let a
    malformed answer quietly improve our score."""
    out = []
    try:
        data = json.loads(_extract_json(text))
    except Exception:
        data = {}
    by_idx = {}
    for item in (data.get('verdicts') or []):
        if not isinstance(item, dict):
            continue
        idx = item.get('idx')
        if isinstance(idx, int):
            by_idx[idx] = item

    for i, row in enumerate(rows or []):
        item = by_idx.get(i) or {}
        verdict = (str(item.get('verdict') or '')).strip().lower()
        if verdict not in VERDICTS:
            verdict = 'unclear'
        quote = (str(item.get('quote') or '')).strip()
        rec = dict(row)
        rec.update({
            'verdict': verdict,
            'why': (str(item.get('why') or '')).strip()[:300],
            'quote': quote[:200],
            'quote_supported': (quote_supported(quote, row)
                                if verdict == 'wrongly_hidden' else None),
        })
        out.append(rec)
    return out


def _extract_json(text):
    raw = str(text or '')
    start = raw.find('{')
    end = raw.rfind('}')
    if start < 0 or end <= start:
        return '{}'
    return raw[start:end + 1]


def summarize(verdicts, stats=None):
    """The number, plus everything needed to distrust it."""
    counts = {v: 0 for v in VERDICTS}
    by_reason = {}
    supported = 0
    unsupported = 0
    for rec in (verdicts or []):
        v = rec.get('verdict') or 'unclear'
        counts[v] = counts.get(v, 0) + 1
        slot = by_reason.setdefault(
            rec.get('reason') or 'unknown', {x: 0 for x in VERDICTS})
        slot[v] = slot.get(v, 0) + 1
        if v == 'wrongly_hidden':
            if rec.get('quote_supported'):
                supported += 1
            else:
                unsupported += 1

    judged = counts['rightly_hidden'] + counts['wrongly_hidden']
    rate = (counts['wrongly_hidden'] / judged) if judged else None
    rate_supported = (supported / judged) if judged else None

    return {
        'counts': counts,
        'judged': judged,
        'wrong_hide_rate': rate,
        'wrong_hide_rate_quote_backed': rate_supported,
        'wrongly_hidden_quote_backed': supported,
        'wrongly_hidden_unbacked': unsupported,
        'by_reason': by_reason,
        'sampled': (stats or {}).get('sampled'),
        'total_hidden': (stats or {}).get('total_hidden'),
        'total_by_reason': (stats or {}).get('total_by_reason') or {},
        'recorded_hides_only': True,
    }
