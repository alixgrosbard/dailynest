"""B1 phase 1 — render manifest + conservation check.

PURE module: no DB, no Flask, no imports from the rest of the app. The
digest sender is the only writer (it stamps each emitted operational row
with a stable-key HTML comment and records the key in a per-render ledger);
this module owns the marker format and the set algebra that turns
(ledger, final HTML) into a manifest.

The invariant being checked (conservation):
    R = keys RECORDED at the emit sites during the render
    F = keys PARSED out of the marker comments in the FINAL base_html
    R - F = dropped_after_emit — see the warning below. NOT a drop count.
    F - R = untraced_rows — HTML rows nobody recorded. The only real
            defect class this instrument exists to catch.

*** dropped_after_emit IS NOT A COUNT OF DROPPED ROWS. NEVER READ IT AS ONE. ***
`_emit` lives inside `_v2_render_sorted_rows`, which one `_generate_html_v2`
calls ~22 times, with several call sites re-rendering the SAME bucket under
different candidate branches; the ledger resets once per `_generate_html_v2`,
not once per call. So R is "every emit call made during assembly", and
R - F is DOMINATED BY EXPLORATORY RE-EMISSION — keys minted by a branch that
was never the one assembled into the final html.

Measured on delivered bytes (2026-08-06, francesmfontaine): the shipped
digest carried 32 markers running r0110..r0181, so 109 emit calls preceded
the FIRST row that shipped. Every one of those 109 is in dropped_after_emit
and not one of them is a dropped row.

The honest reading:
  - keys below min(shipped key)   -> exploratory re-emission. Meaningless.
  - gaps INSIDE the shipped span  -> candidate real removals (autofix
                                     dup-delete, byte-budget trim, contract
                                     subtraction). Still only candidates.
Any grader that wants a drop signal reads `scan_dispositions`, which exists
for exactly that and is honest about it.

No substring matching against row text, no counting of other markers
(<!--dn-row--> etc.): keys only, over the final bytes.

Flag: RENDER_MANIFEST_ENABLED (default OFF, read at call time so a Render
env flip takes effect on the next send, no redeploy). OFF = the sender
stamps zero markers, writes zero rows, and the HTML is byte-identical.

CONSENT (pre-flip fix, post-ba17f81): manifest_enabled() alone is NOT the
gate at the digest_sender call sites. Mirroring smart_scanner's
scan_dispositions ledger, digest_sender additionally requires the account's
email to be in measurement_consent.CONSENTED_ACCOUNTS before it stamps a marker
or persists a row — see digest_sender.DigestSender._manifest_write_allowed.
This module stays pure (no DB/consent lookup here) on purpose; the consent
check lives with the account context, in digest_sender.py.
"""
import os
import re

# The marker is an HTML comment (invisible to readers, survives every
# renderer sink because it is prepended to the exact row string). Key
# charset is deliberately narrow so the parse regex can never over-match.
_MARKER_RE = re.compile(r'<!--dn-mf:([A-Za-z0-9_\-]+)-->')


def manifest_enabled() -> bool:
    """RENDER_MANIFEST_ENABLED, default OFF, read at call time."""
    raw = (os.environ.get('RENDER_MANIFEST_ENABLED') or '').strip().lower()
    return raw in ('1', 'true', 'yes', 'on')


def marker(key: str) -> str:
    """The stable-key comment prepended to one emitted row's HTML."""
    return f'<!--dn-mf:{key}-->'


def parse_marker_keys(html: str) -> list:
    """Every manifest key in the HTML, in order of appearance (with
    duplicates, so callers can see a doubled row as occurrences > keys)."""
    return _MARKER_RE.findall(html or '')


def strip_markers(text: str) -> str:
    """Remove every dn-mf marker comment from text. Pre-flip fix (defect B):
    with the flag ON, the marker is a unique per-row key, so two
    byte-identical customer-visible rows become two distinct strings —
    which breaks anything counting/deduping DISTINCT row strings for a
    customer-visible purpose (subject "+N more", surviving-row counts).
    Callers doing that kind of comparison should compare stripped copies,
    not raw row strings. Flag OFF = no markers present = no-op, so this is
    safe to call unconditionally."""
    return _MARKER_RE.sub('', text or '')


# A folded row's provenance can legitimately span several source emails
# (event_consolidation.select_survivor collapses a group to one survivor and
# records every member's source id in _source_email_ids). Bounded so one
# pathological fold can't balloon a manifest row.
_MAX_SOURCE_EMAIL_IDS = 12


def item_attrs(it) -> dict:
    """Small JSON-safe attribute snapshot of an emitted row's item dict.
    Bounded fields, stringified, truncated — the manifest is an audit
    record, not a second copy of the item.

    `source_email_ids` (a LIST) is the fold-aware provenance set: the
    survivor's own source id plus every folded member's. Without it a demand
    item that arrived behind a fold has no traceable provenance, because
    select_survivor keeps only the survivor's id in `source_email_id`."""
    if not isinstance(it, dict):
        return {}
    out = {}
    # 'change' is the schedule-change block's title field — that producer
    # carries neither `title` nor `task`, so without it a marked
    # schedule-change row would land in rows_json with no text at all.
    for field in ('title', 'task', 'change', 'date', 'deadline', 'child',
                  'child_name', 'source_email_id', 'gmail_id', 'event_id',
                  'action_id', 'id'):
        v = it.get(field)
        if v is None or v == '':
            continue
        try:
            out[field] = str(v)[:200]
        except Exception:
            continue
    # Fold provenance. Union of the survivor's own id and the recorded
    # member ids, de-duplicated, order-stable, bounded. Only written when it
    # adds something beyond the single-id fields above.
    try:
        ids = []
        folded = it.get('_source_email_ids')
        for v in (folded if isinstance(folded, (list, tuple)) else ()):
            s = str(v)[:200] if v not in (None, '') else ''
            if s and s not in ids:
                ids.append(s)
        for field in ('source_email_id', 'gmail_id'):
            s = out.get(field) or ''
            if s and s not in ids:
                ids.append(s)
        if ids:
            out['source_email_ids'] = ids[:_MAX_SOURCE_EMAIL_IDS]
    except Exception:
        pass
    return out


def check_conservation(manifest_keys, html) -> dict:
    """Set algebra over the FINAL html. manifest_keys = R (keys recorded at
    the emit sites); the markers parsed from html = F. Returns:
      found_keys         — F in order of first appearance (deduped)
      html_row_count     — total marker OCCURRENCES in html
      dropped_after_emit — sorted list, R - F (expected class)
      untraced_rows      — list, F - R (the defect class)
      conservation_ok    — True iff untraced_rows is empty
    A dropped row never breaks conservation; an untraced one always does."""
    recorded = set(manifest_keys or [])
    occurrences = parse_marker_keys(html)
    found = []
    seen = set()
    for k in occurrences:
        if k not in seen:
            seen.add(k)
            found.append(k)
    dropped = sorted(recorded - seen)
    untraced = [k for k in found if k not in recorded]
    return {
        'found_keys': found,
        'html_row_count': len(occurrences),
        'dropped_after_emit': dropped,
        'untraced_rows': untraced,
        'conservation_ok': len(untraced) == 0,
    }


def build_manifest(recorded_rows, html) -> dict:
    """The per-send manifest. recorded_rows is the sender's ledger: a list
    of (key, kind, attrs_dict) appended at the two emit sites. html is the
    FINAL base_html about to ship (post-autofix, post-contract).

    Manifest rows = F, attributes joined from the ledger by key — the rows
    the reader actually sees, described by what the renderer knew about
    them. Keys in F with no ledger entry are counted in untraced_rows and
    get no row (there is nothing truthful to say about them)."""
    recorded = []
    for entry in (recorded_rows or []):
        try:
            key, kind, attrs = entry
        except (TypeError, ValueError):
            continue
        recorded.append((str(key), str(kind or ''),
                         attrs if isinstance(attrs, dict) else {}))
    cons = check_conservation([k for k, _, _ in recorded], html)
    by_key = {k: (kind, attrs) for k, kind, attrs in recorded}
    rows = []
    for k in cons['found_keys']:
        if k not in by_key:
            continue
        kind, attrs = by_key[k]
        row = {'key': k, 'kind': kind}
        row.update(attrs)
        rows.append(row)
    return {
        'rows': rows,
        'manifest_row_count': len(rows),
        'html_row_count': cons['html_row_count'],
        'dropped_after_emit': cons['dropped_after_emit'],
        'untraced_rows': cons['untraced_rows'],
        'conservation_ok': cons['conservation_ok'],
    }
