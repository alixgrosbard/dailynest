"""Mechanical report card for a sent letter.

The harness Alix asked for (2026-08-25): grade the letter the way Gmail
shows it — the final HTML plus the subject line — instead of patching a
new rule after each bad send. This module is the first piece: pure,
deterministic checks with no model call and no network. It can run as a
ship gate in tests, and nightly over real sends pulled from Resend.

Every check here corresponds to a real defect seen in shipped letters on
2026-08-25:

- subject/preheader naming an item the body never shows (Courtney, Meg,
  Heather)
- the same item rendered twice (Sarah's homework as both to-do and event,
  Andrea's skating form on two kids, Jordan's four duplicate pairs)
- one item both dated and in "Date to confirm" (Heather's Spirit Night)
- a row naming one registered kid in its text but pilled with another
  (Becky's SAT/internship on her four-year-old)
- titles cut off mid-thought

Findings are dicts: {check, severity, detail}. severity 'fail' means a
parent would notice and object; 'warn' means worth a look.
"""

from __future__ import annotations

import html as _htmllib
import re
from typing import Optional

# Row titles render in a Fraunces 17-18px div with line-height 1.3x
# (footer prose is 1.45); pills are the rounded spans. Both the Aug-14
# and Aug-25 markup generations match.
_TITLE_RE = re.compile(
    r"<div style=\"font-family:'Fraunces',Georgia,serif;font-size:1[78]px;"
    r"[^\"]*line-height:1\.3[^\"]*\">(.*?)</div>",
    re.S,
)
_PILL_RE = re.compile(
    r"<span style=\"[^\"]*border-radius:100px;[^\"]*\">([^<]{1,40})</span>"
)
_EYEBROW_RE = re.compile(
    r"<!--dn-eyebrow-->(?:<!--[^>]*-->)*<div[^>]*>(.*?)</div>", re.S
)
_PREHEADER_RE = re.compile(
    r"<div style=\"display:none;[^\"]*\">(.*?)</div>", re.S
)
# "Date to confirm" undated entries render in their own 14px div ending
# with a See email link.
_UNDATED_RE = re.compile(
    r"<div style=\"[^\"]*font-size:14px;color:#2A2A33;[^\"]*\">(.*?)<a ", re.S
)

_GREETING_RE = re.compile(
    r"^(good (morning|evening|afternoon)|your (day|morning|week))", re.I
)

# Words that end a title only when something was cut off.
_DANGLING_TAIL = re.compile(
    r"\b(and|or|for|the|a|an|to|with|at|of|in|on|by)(\.{3}|\u2026)$", re.I
)

_STOPWORDS = frozenset(
    "the a an and or for to of in on at with by from your you kid kids "
    "school day new due this that week today tomorrow".split()
)


def _clean(fragment: str) -> str:
    """HTML fragment -> plain comparable text."""
    text = re.sub(r"<[^>]+>", " ", fragment)
    text = _htmllib.unescape(text)
    text = text.replace("\u00b7", " ").replace("\u2026", "...")
    return re.sub(r"\s+", " ", text).strip()


def _tokens(text: str) -> frozenset:
    words = re.findall(r"[a-z0-9']+", text.lower())
    return frozenset(
        w for w in words
        if len(w) > 2 and w not in _STOPWORDS
        # Bare years carry no identity ("2026-2027" is in every fall
        # title); the exact-number guard in _similar still compares them.
        and not re.fullmatch(r"20\d\d", w)
    )


def _similar(a: str, b: str) -> bool:
    """Same item in different words.

    Rule: the smaller title's tokens are almost all contained in the
    bigger one (a short event title inside a long to-do phrasing is the
    real duplicate shape). Guard: when both titles carry numbers and the
    numbers differ ($50 vs $65 fines, Lesson 1 vs Lesson 2), they are
    different items even if every word matches.
    """
    na = set(re.findall(r"\d+", a))
    nb = set(re.findall(r"\d+", b))
    if na and nb and na != nb:
        return False
    ta, tb = _tokens(a), _tokens(b)
    if len(ta) > len(tb):
        ta, tb = tb, ta
    if len(ta) < 3:
        return False
    return len(ta & tb) >= max(3, int(0.8 * len(ta)))


def parse_letter(html: str) -> dict:
    """Extract what a parent actually sees: sections, row titles, pills,
    the preheader, and the undated pile."""
    preheader = ""
    m = _PREHEADER_RE.search(html)
    if m:
        preheader = _clean(m.group(1))

    sections = [_clean(s) for s in _EYEBROW_RE.findall(html)]

    rows = []  # (title, pills) in document order
    for m in _TITLE_RE.finditer(html):
        title = _clean(m.group(1))
        if not title:
            continue
        # Pills live in the 600 chars around the title cell.
        window = html[max(0, m.start() - 600): m.start()]
        pills = [
            _clean(p)
            for p in _PILL_RE.findall(window)
            if not _clean(p).startswith("+")
        ]
        rows.append({"title": title, "pills": pills})

    undated = [_clean(t) for t in _UNDATED_RE.findall(html)]
    body_text = _clean(html)
    return {
        "preheader": preheader,
        "sections": sections,
        "rows": rows,
        "undated": undated,
        "body_text": body_text,
    }


def _named_item(line: str) -> str:
    """The item a subject/preheader names, stripped of framing."""
    line = re.sub(r"\s*\+\s*\d+\s+more\s*$", "", line).strip()
    line = re.sub(
        r"^(today|tomorrow|coming up|this week)\s*:\s*", "", line, flags=re.I
    )
    return line.strip()


def check_subject_matches_body(subject: str, parsed: dict) -> list:
    """The item the subject names must appear in the rendered body."""
    named = _named_item(subject or "")
    if not named or _GREETING_RE.match(named):
        return []
    hay = _tokens(parsed["body_text"])
    need = _tokens(named)
    if not need:
        return []
    missing = need - hay
    if len(missing) > max(0, len(need) // 3):
        return [{
            "check": "subject_matches_body",
            "severity": "fail",
            "detail": f"subject names '{named}' but the body never shows it",
        }]
    return []


def check_preheader_matches_body(parsed: dict) -> list:
    """The preheader is the second subject line; it can't name a ghost."""
    named = _named_item(parsed["preheader"])
    if not named or _GREETING_RE.match(named) or len(_tokens(named)) < 2:
        return []
    hay = _tokens(parsed["body_text"] .replace(parsed["preheader"], ""))
    need = _tokens(named)
    missing = need - hay
    if len(missing) > max(0, len(need) // 3):
        return [{
            "check": "preheader_matches_body",
            "severity": "fail",
            "detail": f"preheader names '{named}' but the body never shows it",
        }]
    return []


def check_duplicate_rows(parsed: dict) -> list:
    """The same item should not render twice, even reworded."""
    findings = []
    titles = [r["title"] for r in parsed["rows"]]
    seen_pairs = set()
    for i in range(len(titles)):
        for j in range(i + 1, len(titles)):
            if _similar(titles[i], titles[j]):
                key = tuple(sorted((titles[i][:60], titles[j][:60])))
                if key in seen_pairs:
                    continue
                seen_pairs.add(key)
                findings.append({
                    "check": "duplicate_rows",
                    "severity": "fail",
                    "detail": f"same item twice: '{titles[i][:80]}' / '{titles[j][:80]}'",
                })
    return findings


def check_date_contradiction(parsed: dict) -> list:
    """An item can't have a date row AND sit in 'Date to confirm'."""
    findings = []
    for u in parsed["undated"]:
        for r in parsed["rows"]:
            if _similar(u, r["title"]):
                findings.append({
                    "check": "date_contradiction",
                    "severity": "fail",
                    "detail": (
                        f"'{u[:80]}' has a dated row but also sits in "
                        "Date to confirm"
                    ),
                })
                break
    return findings


def check_wrong_kid_pill(parsed: dict, roster: Optional[list]) -> list:
    """A row whose text names registered kid A must not be pilled kid B.

    roster: list of first names (strings). Case-insensitive. Multi-kid
    pills and Family pills are exempt; the check fires only on a single
    named-kid pill contradicted by a different registered name in the
    title text.
    """
    if not roster:
        return []
    names = {n.strip().lower() for n in roster if n and n.strip()}
    findings = []
    for r in parsed["rows"]:
        kid_pills = [
            p for p in r["pills"] if p.lower() in names
        ]
        if len(kid_pills) != 1:
            continue
        pill = kid_pills[0].lower()
        title_words = set(re.findall(r"[a-z']+", r["title"].lower()))
        others = (names - {pill}) & title_words
        if others:
            findings.append({
                "check": "wrong_kid_pill",
                "severity": "fail",
                "detail": (
                    f"row names {sorted(others)} in its text but is "
                    f"pilled '{kid_pills[0]}': '{r['title'][:80]}'"
                ),
            })
    return findings


def check_truncated_titles(parsed: dict) -> list:
    """A title ending mid-thought reads broken."""
    findings = []
    for r in parsed["rows"]:
        if _DANGLING_TAIL.search(r["title"]):
            findings.append({
                "check": "truncated_titles",
                "severity": "warn",
                "detail": f"title ends mid-thought: '{r['title'][:80]}'",
            })
    return findings


def grade_letter(subject: str, html: str, roster: Optional[list] = None) -> dict:
    """Run every mechanical check. Returns {'findings': [...], 'fails': n,
    'warns': n, 'rows': n}."""
    parsed = parse_letter(html)
    findings = []
    findings += check_subject_matches_body(subject, parsed)
    findings += check_preheader_matches_body(parsed)
    findings += check_duplicate_rows(parsed)
    findings += check_date_contradiction(parsed)
    findings += check_wrong_kid_pill(parsed, roster)
    findings += check_truncated_titles(parsed)
    return {
        "findings": findings,
        "fails": sum(1 for f in findings if f["severity"] == "fail"),
        "warns": sum(1 for f in findings if f["severity"] == "warn"),
        "rows": len(parsed["rows"]),
    }
