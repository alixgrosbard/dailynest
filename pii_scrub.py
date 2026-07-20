"""Render-time PII scrubber for action item titles and event titles.

Born from a real shipped incident (Jul 19 2026): an NHS patient ID number
(format NNN NNN NNNN — 10 digits) from a GP vaccination email was copied
verbatim by the parser into an action item task and appeared in plain text
in the sent digest. Sensitive personal health identifiers have no place in a
parent's digest; they belong in the source email and the health portal only.

This module is a pure, dependency-free scrubber. It does NOT call an LLM and
does NOT touch the database. It targets a narrow, well-defined PII shape:

  - UK NHS numbers: 10 digits grouped NNN NNN NNNN (with single spaces)
    e.g. "733 681 9125"

The scrubber runs at the universal title/task render chokepoint
(_v2_sanitize_title in digest_sender.py) so it covers both event titles and
action tasks without any additional call sites.

Gate: PII_SCRUB_MEDICAL_IDS_ENABLED env var (default OFF, read at call time).
Fail-open: any scrub error returns the original text unchanged.
"""

import os as _os
import re as _re

# NHS number: 10 digits grouped as NNN NNN NNNN with single spaces.
# Negative lookbehind/lookahead on digits prevents matching inside longer runs
# (e.g. "12 123 456 7890" — a phone number with country code prefix).
_NHS_RE = _re.compile(r'(?<!\d)\d{3} \d{3} \d{4}(?!\d)')

# Replacement token. Square-bracketed so it reads as a signal to the parent,
# not as garbled text, and so they know to check the source email if needed.
_REDACT_TOKEN = '[ID redacted]'


def medical_ids_scrub_enabled() -> bool:
    """Default-OFF. Read at call time so a Render env-var flip takes effect
    on the next digest run without a redeploy."""
    v = _os.environ.get('PII_SCRUB_MEDICAL_IDS_ENABLED', '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


def scrub_medical_ids(text: str) -> str:
    """Strip NHS-format patient ID numbers from `text`.

    Returns the cleaned string, or the original on any error (fail-open).
    Byte-identical when no match is found.

    Only targets the spaced 10-digit NHS format (NNN NNN NNNN) — the exact
    shape that appeared in the Jul-19 incident. Compact 10-digit runs are
    not targeted to avoid false-positives on zip codes, phone numbers, etc.
    """
    if not text:
        return text
    try:
        cleaned = _NHS_RE.sub(_REDACT_TOKEN, text)
        if cleaned != text:
            print(f"[pii_scrub] NHS number redacted from title/task text")
        return cleaned
    except Exception as exc:
        print(f"[pii_scrub] scrub error (fail-open): {exc}")
        return text
