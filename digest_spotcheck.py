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

REVIEW_MODEL = "claude-sonnet-4-6"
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

Write each finding for a busy, non-technical parent (the founder) - plain
English, no engineer jargon (no "orphan rows", "null", "render", "DOM", byte
sizes). Say what a reader would notice, e.g. "Jack's camp items show up with no
camp name attached."

Return ONLY JSON, no prose:
{"findings": [{"severity": "low|medium|high", "message": "one plain sentence"}]}
If the digest looks clean, return {"findings": []}."""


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


def review_digest(client, digest_text, user="", model=REVIEW_MODEL):
    """Review one digest with the model. Returns (findings, usage).

    findings: list[Finding] (layer='review', each tagged known/novel).
    usage:    {'input_tokens': int, 'output_tokens': int}.

    FAILS OPEN: on any error (network, timeout, bad JSON) returns ([], zero
    usage). The review must never be able to break or block a send.
    """
    zero = {"input_tokens": 0, "output_tokens": 0}
    try:
        resp = client.messages.create(
            model=model,
            max_tokens=1024,
            messages=[{
                "role": "user",
                "content": f"{RUBRIC}\n\n--- DIGEST (rendered text) ---\n{digest_text}",
            }],
        )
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
