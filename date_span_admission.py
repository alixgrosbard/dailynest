"""B2 relational date-ownership grounding (Convergence Plan Amendment B2).

date_resolver.resolve_and_admit already does deterministic, mechanically
verified date resolution (the C5 fix for the weekday-proximity hole: it
resolves the actual calendar date from an anchor instead of accepting any
date within 10 days whose weekday word merely appears somewhere nearby).

What it has never had is a way to know WHICH part of a multi-item email
belongs to a GIVEN item. Today's only caller (main.py's DATE_RESOLVER_SHADOW
block) hands it the WHOLE email body as source_text for every item pulled
from that email. Live shadow evidence pulled 2026-08-10 (Render logs,
2026-08-06 through 2026-08-09, DATE_RESOLVER_SHADOW allowlist) shows this
producing noisy CONFLICT verdicts on exactly the shape Amendment B2
anticipated: a camp newsletter naming several different weekly session dates
resolves one item's parsed date against a stray date that actually belongs
to a DIFFERENT week ("August Mini Camp -- (Ages 3-5)" logged as CONFLICT
twice in the same run, once each against 2026-08-17 and 2026-08-24 -- two
real weeks of the same camp, not two disagreements). Whole-body matching
cannot tell those apart from a genuine wrong-date bug.

This module closes the gap the way the plan's Phase 3 text specifies: the
model itself is asked to quote the literal source sentence it derived a date
from (`date_span`), and this module mechanically verifies that quote is real
(appears in the actual email, defeating a hallucinated span) before handing
ONLY that local text -- not the whole body -- to
date_resolver.resolve_and_admit.

FAIL-OPEN BY DESIGN: an item with no date_span, or a date_span that can't be
verified against the body, is not admitted OR rejected here -- it signals
"no local grounding available" (`None`) and the caller falls back to
whatever the incumbent/whole-body path already does. This module can only
ever ADD a stricter true-positive path; it can never make today's safety net
weaker. See tests/test_date_span_admission.py for the acceptance fixtures:
same-email-different-event date bleed (B2) and a hallucinated span (defeats
a model that invents a plausible-looking quote it never actually said).
"""
import os
import re
import unicodedata

import date_provenance
import date_resolver

# Minimum normalized-span length before we trust a match. Below this, a
# short generic phrase ("this week", "Friday") could accidentally appear
# elsewhere in the body for reasons that have nothing to do with the date
# being checked, defeating the whole point of asking for a literal quote.
_MIN_SPAN_LEN = 8

_SMART_PUNCT = {
    '‘': "'", '’': "'", '“': '"', '”': '"',
    '–': '-', '—': '-', ' ': ' ',
}


def _normalize(text):
    """Fold whitespace, smart quotes/dashes, and case so a real quote isn't
    rejected by typographic noise a copy-paste (by a model or a person)
    routinely introduces. NOT a fuzzy match -- still requires the substance
    of the span to appear verbatim once folded."""
    if not text:
        return ''
    t = unicodedata.normalize('NFKC', text)
    for bad, good in _SMART_PUNCT.items():
        t = t.replace(bad, good)
    t = t.lower()
    t = re.sub(r'\s+', ' ', t).strip()
    # Collapse any spacing around a hyphen so "Saturday—August" (em-dash,
    # no spaces) and "Saturday - August" (hyphen, spaced) compare equal —
    # a real quote shouldn't fail verification over which dash style and
    # spacing the source used.
    t = re.sub(r'\s*-\s*', '-', t)
    return t


def verify_span(span, body):
    """True iff `span` is a real, non-trivial substring of `body` once both
    are normalized. False (including for a missing/short span) never raises
    and never claims grounding it can't back up."""
    ns = _normalize(span)
    if len(ns) < _MIN_SPAN_LEN:
        return False
    nb = _normalize(body)
    if not nb:
        return False
    return ns in nb


def _item_span(item):
    for k in ('date_span', '_date_span'):
        v = item.get(k) if isinstance(item, dict) else None
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ''


def local_admit(item, body, anchor_iso, tz=None):
    """Resolve+admit ONE item against ONLY its own quoted span, not the whole
    email. Returns a date_resolver.Resolution on success, or None when no
    verified local span is available -- the caller must fall back to the
    existing whole-body path in that case, unchanged from today's behavior.
    """
    if not isinstance(item, dict):
        return None
    span = _item_span(item)
    if not span or not verify_span(span, body):
        return None
    return date_resolver.admit_item(item, span, anchor_iso, tz=tz)


# ---------------------------------------------------------------------------
# Shadow-mode flag. Default OFF, read at call time (same idiom as
# date_resolver.shadow_enabled). Gated on BOTH this flag AND the same
# 5-friendly date_provenance allowlist the incumbent shadow already uses --
# this can only ever ADD logging for users already being watched, never
# widen the blast radius on its own.
# ---------------------------------------------------------------------------

def shadow_enabled():
    """True when DATE_SPAN_ADMISSION_SHADOW is set truthy. Read at call time."""
    v = (os.environ.get('DATE_SPAN_ADMISSION_SHADOW') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


def _resolver_verdict(res):
    if res is None:
        return 'NO_SPAN'
    if res.reason == 'resolver_conflict':
        return 'CONFLICT'
    if res.admitted:
        return 'ADMIT'
    return 'TRAY'


def run_shadow(user_email, items, body, anchor_iso, global_resolutions,
               context='digest', tz=None):
    """Run local_admit for each item alongside the ALREADY-COMPUTED
    whole-body resolver verdicts (global_resolutions, positionally aligned
    with items -- pass what date_resolver.resolve_and_admit returned for the
    same batch) and log the three-way comparison: does narrowing to the
    item's own quoted span change the verdict? NEVER alters anything, never
    raises -- any error is logged and swallowed exactly like
    date_resolver.run_shadow.

    Gate: BOTH shadow_enabled() (DATE_SPAN_ADMISSION_SHADOW) AND
    date_provenance.user_in_date_allowlist(user_email) must hold.
    """
    try:
        if not shadow_enabled():
            return None
        if not date_provenance.user_in_date_allowlist(user_email):
            return None
        for idx, item in enumerate(items or []):
            if not isinstance(item, dict):
                continue
            local_res = local_admit(item, body, anchor_iso, tz=tz)
            local_verdict = _resolver_verdict(local_res)
            global_res = (global_resolutions[idx]
                         if idx < len(global_resolutions or []) else None)
            global_verdict = _resolver_verdict(global_res)
            title = (item.get('title') or item.get('task')
                     or item.get('change') or '')[:80]
            span = _item_span(item)
            print(f"[date-span-admission-shadow] ctx={context} "
                  f"user={user_email} item={title!r} "
                  f"span_present={bool(span)} global={global_verdict} "
                  f"local={local_verdict} "
                  f"changed={global_verdict != local_verdict}")
    except Exception as e:
        print(f"[date-span-admission-shadow] error ctx={context} "
              f"user={user_email}: {type(e).__name__}: {e}")
    return None
