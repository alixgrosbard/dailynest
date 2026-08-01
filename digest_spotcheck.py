"""
digest_spotcheck — the AI review layer of the daily Digest Spot-Check.

Reads one already-sent digest and reports, in plain English, anything that
looks wrong but can't be known in advance. This is a REVIEW, never a gate:
review_digest FAILS OPEN — any error, timeout, or unparseable response returns
no findings and never raises, so the review can never affect a digest send.

Kept separate from digest_qa_checks (the deterministic, no-LLM path) on
purpose. The client is injected so this is testable without the network.
"""

import json
import re

from digest_qa_checks import Finding, classify_finding
# One shared Opus-rejects-temperature guard for every measurement instrument
# (sim grader, class-audit passes, this review) so the rule can't drift.
# sim_september is stdlib-only at module level, so this import is safe here.
from sim_september import _model_accepts_temperature

REVIEW_MODEL = "claude-sonnet-4-6"

# Determinism (2026-07-30): the nightly review is a MEASUREMENT instrument,
# not the product, so its sampling is pinned to 0 — same reasoning as
# sim_september's grader. Before this it ran at the model default (temp=1.0),
# so re-reviewing the same digest could produce different findings. Omitted
# entirely for Opus-class models, which 400 on any temperature.
REVIEW_TEMPERATURE = 0.0
_VALID_SEVERITY = {"low", "medium", "high", "catastrophic"}

# The rubric. Plain-English findings, JSON out. Covers wrong-kid, wrong-section,
# and wrong-balance (added per senior review) plus the unpredictable long tail.
RUBRIC = """You are QA-reading ONE real DailyNest daily digest before the founder sees it.
DailyNest turns a parent's school/activity emails into one tidy daily digest.
Report anything wrong; do NOT fix anything. Look for:
1. Wrong kid - an item tied to the wrong child, or labelled "Family" when it's clearly one kid's.
2. Wrong balance - in a multi-kid household, items piled on one kid while a sibling who should have items is empty.
3. Wrong section / grouping - an item in the wrong bucket (a far-future item under "This Week"), school-wide items mis-grouped, a person's name treated as a school.
4. Garbled output - duplicated, empty, truncated, or scrambled titles; raw template tokens; broken HTML; a sentence cut mid-word.
5. Missing dates - clearly has a date in its text but renders undated, or is stamped in the past.
6. Lost context - camp/school content stripped of which camp/school it's from; logistics (bring / time / place) that vanished; a bare title with no context.
7. Embarrassing leakage - marketing/promo/package-pickup or adult-only content shown as a kid item; an empty digest that shouldn't be empty.
8. Mismatch - a subject line that doesn't match the contents.
9. Voice - a row that doesn't read like a calm, capable human wrote it.
10. Contradicting itself - a date, name, or status stated one way in one place and a different way elsewhere in the SAME item (e.g. a task says a deadline "has already passed" right next to a date that is still in the future). This is different from #5: #5 is about a date going missing; this is about two claims in the same item disagreeing with each other.

NOT A DEFECT - do not flag: an item showing NO child's name at all (blank, no pill) when nothing in that item's own text names which kid it's for. DailyNest deliberately leaves the label blank rather than guess wrong when it can't tell - a decided policy, not a bug. Only flag under #1 (Wrong kid) if the item's OWN text actually names a specific child and that name was dropped or replaced with the wrong one - a genuinely blank, contextless item is correct behavior and reads as "less helpful," not "wrong."

Write each finding for a busy, non-technical parent (the founder) - plain
English, no engineer jargon (no "orphan rows", "null", "render", "DOM", byte
sizes). Say what a reader would notice, e.g. "Jack's camp items show up with no
camp name attached."

Return ONLY JSON, no prose:
{"findings": [{"severity": "low|medium|high", "message": "one plain sentence"}]}
If the digest looks clean, return {"findings": []}."""

# Prepended to the rubric when a run date is known, so the reviewer anchors every
# temporal judgment ("far-future", "in the past", "nearly a year away") to the
# real today. Without it the model guessed the current date and mis-flagged near
# dates as distant (2026-07-08: 'balance due by August 1, 2026' — 24 days out —
# flagged as 'nearly a year away'). {date} is ISO YYYY-MM-DD; {weekday} is the
# spelled-out day so the model can also sanity-check weekday claims.
_DATE_ANCHOR = (
    "Today is {weekday}, {date}. Judge every date in the digest RELATIVE to "
    "today: a date within the next few weeks is soon/near, not far-future; only "
    "flag a date as 'in the past' if it is genuinely before today. Do the "
    "arithmetic from today's date, never from a guess.\n\n"
)


def _extract_json(text):
    """Pull the JSON object out of a model reply, tolerating ```json fences
    and leading/trailing prose. Raises on no parseable object."""
    t = (text or "").strip()
    if t.startswith("```"):
        t = re.sub(r"^```[a-zA-Z]*\n?", "", t)
        t = re.sub(r"\n?```$", "", t).strip()
    try:
        return json.loads(t)
    except Exception:
        # Last resort: grab the outermost {...}.
        m = re.search(r"\{.*\}", t, re.DOTALL)
        if not m:
            raise
        return json.loads(m.group(0))


def _date_anchor_prefix(today):
    """Render the today-anchor preamble from an ISO date string (or a
    date/datetime). Returns '' when no usable date is given, so the prompt is
    byte-identical to before for callers that pass nothing. Never raises."""
    if not today:
        return ""
    try:
        from datetime import datetime, date as _date
        if isinstance(today, str):
            dt = datetime.strptime(today[:10], "%Y-%m-%d")
        elif isinstance(today, datetime):
            dt = today
        elif isinstance(today, _date):
            dt = datetime(today.year, today.month, today.day)
        else:
            return ""
        return _DATE_ANCHOR.format(
            weekday=dt.strftime("%A"), date=dt.strftime("%Y-%m-%d"))
    except Exception:
        return ""


def review_digest(client, digest_text, user="", model=REVIEW_MODEL, today=None):
    """Review one digest with the model. Returns (findings, usage).

    findings: list[Finding] (layer='review', each tagged known/novel).
    usage:    {'input_tokens': int, 'output_tokens': int}.

    ``today`` (ISO 'YYYY-MM-DD' or a date/datetime) anchors the reviewer's
    temporal judgments. When omitted the prompt is unchanged (the model has no
    date anchor — the pre-2026-07-08 behavior).

    FAILS OPEN: on any error (network, timeout, bad JSON) returns ([], zero
    usage). The review must never be able to break or block a send.
    """
    zero = {"input_tokens": 0, "output_tokens": 0}
    anchor = _date_anchor_prefix(today)
    try:
        create_kwargs = {
            "model": model,
            "max_tokens": 1024,
            "messages": [{
                "role": "user",
                "content": f"{anchor}{RUBRIC}\n\n--- DIGEST (rendered text) ---\n{digest_text}",
            }],
        }
        # Measurement call: pinned for reproducible findings (see
        # REVIEW_TEMPERATURE). Opus-class models reject the kwarg — omit it.
        if _model_accepts_temperature(model):
            create_kwargs["temperature"] = REVIEW_TEMPERATURE
        resp = client.messages.create(**create_kwargs)
    except Exception as e:
        print(f"[spotcheck] review call failed for {user or '?'}: {e}")
        return [], zero

    usage = {
        "input_tokens": int(getattr(getattr(resp, "usage", None), "input_tokens", 0) or 0),
        "output_tokens": int(getattr(getattr(resp, "usage", None), "output_tokens", 0) or 0),
    }

    try:
        text = resp.content[0].text
        data = _extract_json(text)
        raw = data.get("findings", []) if isinstance(data, dict) else []
    except Exception as e:
        print(f"[spotcheck] could not parse review for {user or '?'}: {e}")
        return [], usage

    findings = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        msg = (item.get("message") or "").strip()
        if not msg:
            continue
        sev = (item.get("severity") or "").strip().lower()
        if sev not in _VALID_SEVERITY:
            sev = "medium"
        bucket, _issue = classify_finding(msg)
        findings.append(Finding(
            check_id="ai_review",
            layer="review",
            severity=sev,
            message=msg,
            user=user,
            bucket=bucket,
            can_pre_send=False,
        ))
    return findings, usage
