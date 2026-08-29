"""Keep ADMIN_KEY out of Render's log stream.

Every cron in this repo triggers a web endpoint with `params={'key':
admin_key}`. `requests` builds that into the final URL, and both
`requests.HTTPError` and any traceback that crosses `requests` carry
the URL verbatim. So a plain `print(f"... {e}")` or a bare
`traceback.print_exc()` writes

    https://dailynest.io/admin/...?key=<the real admin key>

into Render's logs, in the clear, where it stays.

`cron_lup_aggregator` learned this the hard way in May and grew a
private `_redact_secrets`. Nothing else adopted it, so four crons kept
leaking -- `cron_digest_qa`, `cron_regression_checks`,
`cron_weekly_number`, and `cron_production_log_audit`, which shipped
with the defect on 2026-08-28. This module is that one helper, in one
place, so the next cron inherits the fix instead of repeating the bug.

Deliberately dependency-free: the cron services install only
`requests` (some only that), so this must import on a bare
interpreter.

SUNSET: none. This is a permanent guard, not a rollout -- it retires
only if the crons stop putting the key in a query string.
"""

from __future__ import annotations

import io
import re
import traceback

# Query-string redaction only: we still want the host and path, because
# "which endpoint failed" is the whole point of the log line.
_SECRET_IN_URL = re.compile(r'([?&](?:key|admin_key|token)=)[^&\s\'"]+', re.I)

REDACTED = 'REDACTED'


def redact_secrets(text) -> str:
    """Strip a secret out of any URL in `text`.

    Safe on None and on non-strings (an exception object, say), so a
    caller can wrap without first coercing.
    """
    if text is None:
        return ''
    if not isinstance(text, str):
        text = str(text)
    return _SECRET_IN_URL.sub(r'\1' + REDACTED, text)


def format_exc_redacted(exc: BaseException | None = None) -> str:
    """The traceback `traceback.print_exc()` would have printed, with
    every secret stripped."""
    buf = io.StringIO()
    if exc is None:
        traceback.print_exc(file=buf)
    else:
        traceback.print_exception(type(exc), exc, exc.__traceback__, file=buf)
    return redact_secrets(buf.getvalue())


def print_exc_redacted(exc: BaseException | None = None) -> None:
    """Drop-in for `traceback.print_exc()` that cannot leak the key."""
    print(format_exc_redacted(exc), end='')
