"""How much of yesterday's mail the writer actually read.

Astra's review of the letter-standard work (2026-10-04): the answer key's
"0 changed letters" proves the fold rules held, not that a heavy day's
emails all reached the writer. `oneshot_digest.plan_writer_chunks` now
records, per letter, how many emails it was handed, how many it read in
full, how many it shortened and how many it left out
(`digest_quality_events`, kind `writer_plan`, written by
`oneshot_digest.record_writer_plan`). This module sums those rows for one
Eastern day so the morning business report can show them beside the
letter standard. Read-only. Fail-open: an unreadable table is
`status: unavailable`, never zeros.
"""

from __future__ import annotations

import json

import letter_standard_nightly as _lsn

EVENT_KIND = 'writer_plan'


def summary_for_day(db, report_day) -> dict:
    start, end = _lsn.day_bounds_utc(report_day)
    fmt = '%Y-%m-%d %H:%M:%S'
    try:
        with db._connection() as conn:
            rows = conn.execute(
                "SELECT detail FROM digest_quality_events WHERE kind = ? "
                "AND created_at >= ? AND created_at < ?",
                (EVENT_KIND, start.strftime(fmt), end.strftime(fmt))).fetchall()
    except Exception:  # noqa: BLE001
        return {'status': 'unavailable', 'report_day': report_day.isoformat()}
    out = {'status': 'complete', 'report_day': report_day.isoformat(),
           'letters': 0, 'emails_in': 0, 'emails_read': 0, 'dropped': 0,
           'shortened': 0, 'letters_dropping': 0, 'letters_shortening': 0,
           'fallbacks': 0, 'most_chunks': 0, 'reply_cut': 0,
           'reply_cut_split': 0, 'letters_reply_cut': 0}
    for (detail,) in rows:
        try:
            plan = json.loads(detail or '{}')
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(plan, dict):
            continue
        out['letters'] += 1
        for key in ('emails_in', 'emails_read', 'dropped', 'shortened'):
            try:
                out[key] += int(plan.get(key) or 0)
            except (TypeError, ValueError):
                pass
        if int(plan.get('dropped') or 0) > 0:
            out['letters_dropping'] += 1
        if int(plan.get('shortened') or 0) > 0:
            out['letters_shortening'] += 1
        for key in ('reply_cut', 'reply_cut_split'):
            try:
                out[key] += int(plan.get(key) or 0)
            except (TypeError, ValueError):
                pass
        try:
            if int(plan.get('reply_cut') or 0) > 0:
                out['letters_reply_cut'] += 1
        except (TypeError, ValueError):
            pass
        if plan.get('fallback'):
            out['fallbacks'] += 1
        out['most_chunks'] = max(out['most_chunks'], int(plan.get('chunks') or 0))
    return out


def report_lines(summary) -> list:
    """Plain-English lines for the morning business report."""
    if not isinstance(summary, dict) or summary.get('status') != 'complete':
        return ["We couldn't tell how much of yesterday's mail the writer read."]
    if not summary.get('letters'):
        return ["No letter recorded how much of its mail the writer read yesterday."]
    lines = ["The writer was handed %d emails across %d letters and read %d of "
             "them in full." % (summary['emails_in'], summary['letters'],
                                summary['emails_read'] - summary['shortened'])]
    if summary.get('shortened'):
        lines.append("%d emails were shortened before the writer saw them, in %d letter%s."
                     % (summary['shortened'], summary['letters_shortening'],
                        '' if summary['letters_shortening'] == 1 else 's'))
    if summary.get('dropped'):
        lines.append("%d emails were left out of the writer's window entirely, in %d "
                     "letter%s. Those letters may be missing things the mail said."
                     % (summary['dropped'], summary['letters_dropping'],
                        '' if summary['letters_dropping'] == 1 else 's'))
    else:
        lines.append("No email was left out of any writer's window.")
    if summary.get('fallbacks'):
        lines.append("%d letter%s used the smallest email size because the normal "
                     "plan failed." % (summary['fallbacks'],
                                       '' if summary['fallbacks'] == 1 else 's'))
    if summary.get('letters_reply_cut'):
        lines.append("The AI's answer was cut off before it finished in %d "
                     "letter%s. What it had written was kept; anything after "
                     "that point was not."
                     % (summary['letters_reply_cut'],
                        '' if summary['letters_reply_cut'] == 1 else 's'))
    if summary.get('reply_cut_split'):
        lines.append("%d long answer%s cut off and asked again in two halves."
                     % (summary['reply_cut_split'],
                        ' was' if summary['reply_cut_split'] == 1 else 's were'))
    return lines
