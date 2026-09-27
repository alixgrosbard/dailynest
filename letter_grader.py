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
- grown-up items in a kid letter (Heather's Empowerly college-consulting
  webinar in the preview line; flight itineraries), and buy/donate asks
  rendered as homework (Heather's $80 all-sports pass)
- the lines under a row saying nothing new, repeating each other, or
  contradicting the title (Venditti's "spelling test" with "math test"
  written underneath)

Findings are dicts: {check, severity, detail}. severity 'fail' means a
parent would notice and object; 'warn' means worth a look.
"""

from __future__ import annotations

import html as _htmllib
import re
from typing import Optional

# Row titles render either in the original inline-style markup or the
# one-brain class-based markup. The grader reads delivered HTML, so changing
# presentation must not make every new row invisible to its checks.
_TITLE_RE = re.compile(
    r"<div(?=[^>]*(?:class=\"[^\"]*\bdn-row-title\b[^\"]*\"|"
    r"style=\"font-family:'Fraunces',Georgia,serif;font-size:1[78]px;"
    r"[^\"]*line-height:1\.3[^\"]*\"))[^>]*>(.*?)</div>",
    re.S,
)
_PILL_RE = re.compile(
    r"<span(?=[^>]*(?:class=\"(?:[^\"\s]+\s+)*dn-kid"
    r"(?:\s+[^\"\s]+)*\"|"
    r"style=\"[^\"]*border-radius:100px;[^\"]*\"))[^>]*>"
    r"([^<]{1,40})</span>"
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

# A row's detail lines: the paragraph <div> under the title, or the
# bullet <li>s when CONTEXT_BULLETS_ENABLED / CAMP_LOGISTICS_BULLETS
# split them out. Same 13px Nunito grey in both shapes.
_DETAIL_BLOCK_RE = re.compile(
    r"<(ul|div) style=\"font-family:Nunito,-apple-system,sans-serif;"
    r"font-size:13px;[^\"]*\">(.*?)</\1>",
    re.S,
)
_LI_RE = re.compile(r"<li[^>]*>(.*?)</li>", re.S)

# The row's own stored identity, taken off its action links. This is what
# lets a finding point at a real row instead of a title, so a repair can
# act on the item that is actually coming back tomorrow.
_ITEM_REF_RE = re.compile(r"kind=(event|action)&(?:amp;)?id=([0-9a-f-]{36})")
_BARE_ACTION_REF_RE = re.compile(r"/(?:done|action)/([0-9a-f-]{36})")
_BARE_EVENT_REF_RE = re.compile(r"/event/([0-9a-f-]{36})")

# Optional purchases and donation asks dressed up as homework. Narrow on
# purpose: an owed balance (library fine, camp balance, band fee) is a
# real obligation and must never be flagged. What we catch is the ASK —
# join to support, donate, sponsor, a storefront, a discount.
_SOLICITATION_RE = re.compile(
    r"\b(join|become a member|membership)\b[^.]{0,60}\b(support|booster)\b"
    r"|\b(donate|donation|sponsorship|sponsor a )\b"
    r"|\b(spirit ?wear|apparel) store\b"
    r"|\b\d{1,2}% off\b|\bshop now\b|\bsitewide\b|\blimited time\b",
    re.I,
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


def _strip_shared_lead(a: str, b: str):
    """Drop the prefix two titles share, because the identity is in what
    comes after it.

    Every row from one school starts with that school's name ("Ethical
    Culture Fieldston School: ..."), and on 2026-08-26 that shared lead
    was enough to make Pre-K Orientation and the first day of school look
    like the same event. Only strips when both sides keep two or more
    words, so a genuinely short title is never reduced to nothing.
    """
    ta, tb = a.split(), b.split()
    i = 0
    while (i < min(len(ta), len(tb))
           and ta[i].lower().strip(':,;-') == tb[i].lower().strip(':,;-')):
        i += 1
    if i and len(ta) - i >= 2 and len(tb) - i >= 2:
        return ' '.join(ta[i:]), ' '.join(tb[i:])
    return a, b


def _different_orgs(a: str, b: str) -> bool:
    """True when each title names its own organisation up front.

    "Endless Summer Camp: last day" and "Central Synagogue Summer Camp
    Session 13: last day" share every generic word and are two different
    camps. Two orgs doing the same kind of thing is two rows.
    """
    ha, hb = a.split(':', 1), b.split(':', 1)
    if len(ha) < 2 or len(hb) < 2:
        return False
    oa, ob = _tokens(ha[0]), _tokens(hb[0])
    if not (oa and ob):
        return False
    # Sharing a generic word is not being the same organisation:
    # "Endless Summer Camp" and "Central Synagogue Summer Camp Session 13"
    # both say "summer camp" and are two different camps. Same org means
    # one name contains the other.
    return not (oa <= ob or ob <= oa)


def _roster_names(roster) -> set:
    """Lowered first names from a roster of strings or dicts.

    A roster entry is either a bare name ('Jack') or a dict carrying a
    grade ({'name': 'Jack', 'grade': '1'}). Every consumer goes through
    here so both shapes work everywhere.
    """
    names = set()
    for entry in roster or []:
        if isinstance(entry, dict):
            n = (entry.get("name") or "").strip().lower()
        else:
            n = (str(entry) or "").strip().lower()
        if n:
            names.add(n)
    return names


def _names_different_kids(a: str, b: str, roster) -> bool:
    """True when the two titles are about different registered kids.

    Anne's letter, 2026-08-26: "Complete Imagine Swimming registration
    for Sam..." and "...for Caroline..." are word-for-word identical
    apart from the child. Two kids' registrations are never one row.
    """
    if not roster:
        return False
    names = _roster_names(roster)
    in_a = names & set(re.findall(r"[a-z']+", a.lower()))
    in_b = names & set(re.findall(r"[a-z']+", b.lower()))
    return bool(in_a and in_b and in_a != in_b)


def _similar(a: str, b: str, roster=None) -> bool:
    """Same item in different words.

    Rule: the smaller title's tokens are almost all contained in the
    bigger one (a short event title inside a long to-do phrasing is the
    real duplicate shape), compared AFTER any shared prefix is removed.

    Three refusals, each from a real false positive: differing numbers
    ($50 vs $65 fines, Pack 6 vs Pack 3), a shared org-name lead, and two
    different registered kids.
    """
    na = set(re.findall(r"\d+", a))
    nb = set(re.findall(r"\d+", b))
    if na and nb and na != nb:
        return False
    if _names_different_kids(a, b, roster):
        return False
    # Word-for-word the same is the same row, however short the title.
    if _tokens(a) and _tokens(a) == _tokens(b):
        return True
    if _different_orgs(a, b):
        return False
    sa, sb = _strip_shared_lead(a, b)
    ta, tb = _tokens(sa), _tokens(sb)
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

    title_spans = list(_TITLE_RE.finditer(html))
    rows = []  # (title, pills, details) in document order
    for i, m in enumerate(title_spans):
        title = _clean(m.group(1))
        if not title:
            continue
        # A row's kid pill sits in the cell to the RIGHT of the title, so
        # in the markup it comes ~54 characters AFTER the title div, not
        # before it. Reading only backwards picked up the PREVIOUS row's
        # pill, which is why the wrong-kid check has never once fired on
        # a real 2.0 letter (2026-08-26). Forward first, then the older
        # markup generations that really do put pills ahead of the title.
        stop_pills = (title_spans[i + 1].start()
                      if i + 1 < len(title_spans) else len(html))
        ahead = html[m.end(): min(stop_pills, m.end() + 600)]
        pills = [
            _clean(p)
            for p in _PILL_RE.findall(ahead)
            if not _clean(p).startswith("+")
        ]
        if not pills:
            window = html[max(0, m.start() - 600): m.start()]
            pills = [
                _clean(p)
                for p in _PILL_RE.findall(window)
                if not _clean(p).startswith("+")
            ]
        # Detail lines belong to this row: everything between this title
        # and the next one.
        stop = (title_spans[i + 1].start()
                if i + 1 < len(title_spans) else len(html))
        details = []
        for tag, inner in _DETAIL_BLOCK_RE.findall(html[m.end():stop]):
            if tag == "ul":
                details += [_clean(li) for li in _LI_RE.findall(inner)]
            else:
                details.append(_clean(inner))
        chunk = html[m.end():stop]
        kind = item_id = ""
        ref = _ITEM_REF_RE.search(chunk)
        if ref:
            kind, item_id = ref.group(1), ref.group(2)
        else:
            bare = _BARE_ACTION_REF_RE.search(chunk)
            if bare:
                kind, item_id = "action", bare.group(1)
            else:
                bare = _BARE_EVENT_REF_RE.search(chunk)
                if bare:
                    kind, item_id = "event", bare.group(1)
        rows.append({
            "title": title,
            "pills": pills,
            "details": [d for d in details if d],
            "kind": kind,
            "id": item_id,
        })

    undated = [_clean(t) for t in _UNDATED_RE.findall(html)]
    # The preheader is not part of the body a parent reads, and leaving
    # it in means a preheader that quotes a row title verbatim proves
    # itself. Cut the hidden div, not the words: `body_text.replace(pre,
    # '')` also deleted the real row and reported a ghost (Allison,
    # Jason, Julie and Lindsay all failed this way on 2026-08-26).
    body_text = _clean(_PREHEADER_RE.sub(" ", html, count=1))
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
    hay = _tokens(parsed["body_text"])
    need = _tokens(named)
    missing = need - hay
    if len(missing) > max(0, len(need) // 3):
        return [{
            "check": "preheader_matches_body",
            "severity": "fail",
            "detail": f"preheader names '{named}' but the body never shows it",
        }]
    return []


def _confident_twin(a: str, b: str) -> bool:
    """Certain enough to hide one copy without a human looking.

    Two shapes only: the titles say exactly the same words, or one
    title's words are entirely inside the other (the "Practice Due"
    event sitting inside the "Ensure Bodie completes the Practice"
    to-do). Anything looser is reported, never folded.
    """
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return False
    if ta == tb:
        return True
    small, big = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    return len(small) >= 3 and small <= big


def _ref(row: dict) -> dict:
    return {"kind": row.get("kind", ""), "id": row.get("id", ""),
            "title": row.get("title", "")}


def check_duplicate_rows(parsed: dict, roster: Optional[list] = None) -> list:
    """The same item should not render twice, even reworded.

    `keep`/`fold` name which copy is worth keeping: the one with more to
    say (longer title, more detail lines). A repair folds the other.
    """
    findings = []
    rows = parsed["rows"]
    seen_pairs = set()
    for i in range(len(rows)):
        for j in range(i + 1, len(rows)):
            a, b = rows[i], rows[j]
            if not _similar(a["title"], b["title"], roster=roster):
                continue
            key = tuple(sorted((a["title"][:60], b["title"][:60])))
            if key in seen_pairs:
                continue
            seen_pairs.add(key)

            def _weight(r):
                return (len(r["details"]), len(r["title"]))
            keep, fold = ((a, b) if _weight(a) >= _weight(b) else (b, a))
            findings.append({
                "check": "duplicate_rows",
                "severity": "fail",
                "detail": (f"same item twice: '{a['title'][:80]}' / "
                           f"'{b['title'][:80]}'"),
                "keep": _ref(keep),
                "fold": _ref(fold),
                # Only a high-confidence twin may be folded automatically.
                # The two errors are not equal: a wrong fold HIDES a real
                # event, a missed one leaves a duplicate in the letter. So
                # a looser match is reported and left alone.
                "confident": _confident_twin(a["title"], b["title"]),
            })
    return findings


def check_repeat_row_id(parsed: dict) -> list:
    """One saved row printed as two rows.

    Allison Hamilton, 2026-08-26: "2nd week in Awana" and "FBC Awana:
    Cubbies week 2" are one stored event, rendered twice — and the first
    row already carries the second as its own sub-line, so she reads the
    same thing three times. The wording is too different for the
    duplicate check to catch, but the identity is not a judgement call:
    same kind, same id, same row.

    Deliberately carries NO `fold` target. Both copies come from one
    saved row, so hiding it takes the real event with it. The fix is in
    the renderer, and this says so.
    """
    seen = {}
    findings = []
    for r in parsed["rows"]:
        if not r.get("id"):
            continue
        key = (r["kind"], r["id"])
        if key in seen:
            findings.append({
                "check": "repeat_row_id",
                "severity": "fail",
                "detail": (f"one saved row printed twice: "
                           f"'{seen[key][:60]}' and '{r['title'][:60]}'"),
            })
        else:
            seen[key] = r["title"]
    return findings


# Style text that escaped into a title. Anchor: Allison Hamilton,
# 2026-08-26, a to-do that read "border-radius: background- RSVP now".
_STYLE_LEAK_RE = re.compile(
    r"\b(border-radius|font-family|font-size|line-height|background|"
    r"letter-spacing|padding|margin|vertical-align|white-space)\b\s*[:-]",
    re.I,
)


def check_broken_title(parsed: dict) -> list:
    """A title that is partly stylesheet is not a title."""
    findings = []
    for r in parsed["rows"]:
        if _STYLE_LEAK_RE.search(r["title"]):
            findings.append({
                "check": "broken_title",
                "severity": "fail",
                "detail": (f"style text ended up in the title a parent "
                           f"reads: '{r['title'][:80]}'"),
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
    names = _roster_names(roster)
    findings = []
    for r in parsed["rows"]:
        kid_pills = [
            p for p in r["pills"] if p.lower() in names
        ]
        if len(kid_pills) != 1:
            continue
        pill = kid_pills[0].lower()
        title_words = set(re.findall(r"[a-z']+", r["title"].lower()))
        # A row naming two of your kids and pilled with one of them is a
        # row about both, not a mislabel. Blanking that pill would throw
        # away something true. Only fire when the pilled child is not in
        # the row at all and a different registered child is.
        if pill in title_words:
            continue
        others = (names - {pill}) & title_words
        if others:
            findings.append({
                "check": "wrong_kid_pill",
                "severity": "fail",
                "detail": (
                    f"row names {sorted(others)} in its text but is "
                    f"pilled '{kid_pills[0]}': '{r['title'][:80]}'"
                ),
                "relabel": _ref(r),
            })
    return findings


# ---------------------------------------------------------------------------
# Grade-band vs roster grade.
#
# Mark Anfang's delivered 2026-08-27 letter: the subject led on "New
# Student Orientation (10th–12th Grade)" pilled on 9th-grader Jay, and a
# library row asserted "Grades 2–5 (Jay's eligible age band)" about the
# same 9th grader. A parent knows their kid's grade instantly; a letter
# that doesn't reads as "it doesn't know my family". Heather's letter had
# the sibling shape the same morning (kindergarten row pilled on the
# older brother). Names alone can't catch any of it — the pill matches a
# real kid; it's the GRADE the row names that contradicts the roster.
#
# Deliberately conservative: fires only when the pilled kid's grade is
# known, the segment's grade mentions cluster into exactly ONE audience,
# and that audience excludes the kid. A segment naming adults / all-ages
# is everyone's mail and never fires. Report-only: this check is not in
# letter_repair's whitelists, so nothing acts on it automatically.

_GB_UNIVERSAL = ("adult", "all ages", "all grades", "all school",
                 "all-school", "schoolwide", "school-wide", "everyone")

# Atomic grade references, matched on lowered text. Every pattern is
# anchored to grade vocabulary (grade / prek / kindergarten) on purpose:
# "Mattheo's 8th birthday" and "Session 13" must never parse.
_GB_ATOMS = (
    # "grades 2–5", "grade 3 to 5"
    (re.compile(r"grades?\s+(\d{1,2})\s*(?:[-–—]|to|through)\s*(\d{1,2})"),
     lambda m: set(range(int(m.group(1)), int(m.group(2)) + 1))),
    # "10th–12th grade", "7th/8th graders", "2nd & 3rd grade"
    (re.compile(r"(\d{1,2})(?:st|nd|rd|th)?\s*(?:[-–—/&]|and)\s*"
                r"(\d{1,2})(?:st|nd|rd|th)?[\s-]*grade(?:rs?)?\b"),
     lambda m: set(range(min(int(m.group(1)), int(m.group(2))),
                         max(int(m.group(1)), int(m.group(2))) + 1))),
    # "prek–1st", "pre-k – 1st grade"
    (re.compile(r"pre[\s-]?k(?:indergarten)?\s*[-–—]\s*(\d{1,2})"
                r"(?:st|nd|rd|th)?(?:[\s-]*grade)?"),
     lambda m: set(range(-1, int(m.group(1)) + 1))),
    # "K-5"
    (re.compile(r"\bk\s*[-–—]\s*(\d{1,2})\b"),
     lambda m: set(range(0, int(m.group(1)) + 1))),
    # "9th grade", "5th graders"
    (re.compile(r"(\d{1,2})(?:st|nd|rd|th)[\s-]*grade(?:rs?)?\b"),
     lambda m: {int(m.group(1))}),
    # "grade 5"
    (re.compile(r"grade\s+(\d{1,2})\b"),
     lambda m: {int(m.group(1))}),
    (re.compile(r"pre[\s-]?k(?:indergarten)?\b"), lambda m: {-1}),
    (re.compile(r"\bkindergart(?:en|ners?)\b"), lambda m: {0}),
)

# Two grade references closer than this merge into one audience
# ("Pre-K and Kindergarten families" is one invitation, not two).
_GB_CLUSTER_GAP = 25


def _grade_ord(value):
    """'Pre-K' → -1, 'K'/'Kindergarten' → 0, '3'/'3rd'/'Grade 3' → 3."""
    if value is None:
        return None
    s = str(value).strip().lower()
    if not s:
        return None
    if "pre" in s and "k" in s:
        return -1
    if s in ("k", "kindergarten", "kinder"):
        return 0
    m = re.search(r"\d{1,2}", s)
    if m:
        n = int(m.group())
        return n if 0 <= n <= 12 else None
    return None


def _roster_grade_map(roster) -> dict:
    """{lowered name: grade ordinal} for roster entries that carry one."""
    out = {}
    for entry in roster or []:
        if not isinstance(entry, dict):
            continue
        n = (entry.get("name") or "").strip().lower()
        g = _grade_ord(entry.get("grade"))
        if n and g is not None:
            out[n] = g
    return out


def _grade_mentions(text: str) -> list:
    """Grade audiences named in one text segment, clustered.

    Returns a list of sets of grade ordinals. Empty when the segment
    names no grade, or names a universal audience (adults, all-school).
    """
    low = (text or "").lower()
    if not low:
        return []
    if any(u in low for u in _GB_UNIVERSAL):
        return []
    atoms = []  # (start, end, set)
    claimed = []
    for pat, to_set in _GB_ATOMS:
        for m in pat.finditer(low):
            span = (m.start(), m.end())
            if any(s < span[1] and span[0] < e for s, e in claimed):
                continue  # an earlier (more specific) pattern owns this
            claimed.append(span)
            atoms.append((m.start(), m.end(), to_set(m)))
    if not atoms:
        return []
    atoms.sort()
    mentions = [atoms[0][2].copy()]
    last_end = atoms[0][1]
    for start, end, grades in atoms[1:]:
        if start - last_end <= _GB_CLUSTER_GAP:
            mentions[-1] |= grades
        else:
            mentions.append(grades.copy())
        last_end = end
    # Far-apart repeats of the SAME band still name one audience ("MS
    # 6th Grade Student Orientation (includes New to District 6th
    # Grade)") — collapse them so the one-mention rule can judge it.
    if len({frozenset(m) for m in mentions}) == 1:
        return [mentions[0]]
    return mentions


def check_grade_band_mismatch(parsed: dict, roster: Optional[list] = None) -> list:
    """A row naming a grade band the pilled kid is not in.

    Needs a roster with grades ({'name': 'Jay', 'grade': '9'}); with a
    names-only roster it never fires, so existing callers are unchanged.
    Single-kid pills only — a band on a Family or multi-kid row is
    ambiguous and skipped. Report-only (not in letter_repair whitelists).
    """
    grades = _roster_grade_map(roster)
    if not grades:
        return []
    findings = []
    for r in parsed["rows"]:
        kid_pills = [p for p in r["pills"] if p.lower() in grades]
        if len(kid_pills) != 1 or len(r["pills"]) != 1:
            continue
        kid = kid_pills[0]
        kd = grades[kid.lower()]
        for seg in [r["title"]] + list(r["details"]):
            mentions = _grade_mentions(seg)
            if len(mentions) != 1:
                continue  # no grade named, or a multi-audience listing
            if kd in mentions[0]:
                break  # the band fits this kid; the row is fine
            findings.append({
                "check": "grade_band_mismatch",
                "severity": "fail",
                "detail": (
                    f"row names a grade band excluding '{kid}' "
                    f"(grade {'Pre-K' if kd == -1 else 'K' if kd == 0 else kd}): "
                    f"'{seg[:80]}'"
                ),
                "relabel": _ref(r),
            })
            break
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


def _adult_hit(text: str):
    """Delegate to the engine's own adult-errand detector so the grader and
    the letter agree on what 'grown-up' means. Fail-open."""
    try:
        from oneshot_digest import _adult_errand_hit
        return _adult_errand_hit(text or "")
    except Exception:
        return None


def check_adult_content(parsed: dict) -> list:
    """Did a grown-up item get through — in a row, or in the preview line?

    Two severities on purpose. A flight itinerary or a college-admissions
    webinar is not kid content at all: fail. A school fundraiser or
    storefront ask is real school mail a parent may want, just not a
    to-do: warn.
    """
    findings = []
    for r in parsed["rows"]:
        blob = " ".join([r["title"]] + r["details"])
        hit = _adult_hit(blob)
        if hit:
            findings.append({
                "check": "adult_content",
                "severity": "fail",
                "detail": f"grown-up item ({hit}): '{r['title'][:80]}'",
                "fold": _ref(r),
            })
            continue
        if _SOLICITATION_RE.search(blob):
            findings.append({
                "check": "sales_ask",
                "severity": "warn",
                "detail": f"an ask to buy or donate, not a task: "
                          f"'{r['title'][:80]}'",
            })
    pre = parsed["preheader"]
    if pre and not _GREETING_RE.match(pre):
        hit = _adult_hit(pre)
        if hit:
            findings.append({
                "check": "adult_content",
                "severity": "fail",
                "detail": f"grown-up item ({hit}) in the inbox preview "
                          f"line: '{pre[:80]}'",
            })
    return findings


def _echoes(line: str, title: str) -> bool:
    """Does this detail line tell the reader nothing the title didn't?

    Uses the engine's own comparator so the grader and the renderer's
    title-echo suppression agree. Falls back to plain containment.
    """
    try:
        from description_hygiene import restates_title
        return bool(restates_title(line, title))
    except Exception:
        a = re.sub(r"[^a-z0-9 ]+", "", (line or "").lower()).strip()
        b = re.sub(r"[^a-z0-9 ]+", "", (title or "").lower()).strip()
        return bool(a) and (a == b or a in b)


def check_context_bullets(parsed: dict) -> list:
    """Are the lines under a row worth reading?

    Three ways they are not: the line just restates the title, two lines
    say the same thing as each other, or a line contradicts the title
    (the row arguing with itself — 'First Practice Spelling Test' with
    'First math test' underneath).
    """
    findings = []
    for r in parsed["rows"]:
        details = r["details"]
        for d in details:
            if _echoes(d, r["title"]):
                findings.append({
                    "check": "bullet_repeats_title",
                    "severity": "warn",
                    "detail": f"line under '{r['title'][:50]}' just says it "
                              f"again: '{d[:70]}'",
                })
        for i in range(len(details)):
            for j in range(i + 1, len(details)):
                if _similar(details[i], details[j]):
                    findings.append({
                        "check": "bullets_repeat_each_other",
                        "severity": "warn",
                        "detail": f"two lines under '{r['title'][:50]}' say "
                                  f"the same thing: '{details[i][:60]}'",
                    })
        findings += _self_contradiction(r)
    return findings


# A row that names one kind of thing in its title and a different kind
# underneath is arguing with itself. Anchor: Venditti 2026-08-25,
# "First Practice Spelling Test" with "First math test" as the detail.
_SUBJECT_WORDS = ('spelling', 'math', 'science', 'reading', 'history',
                  'geography')


def _self_contradiction(row: dict) -> list:
    title_low = row["title"].lower()
    in_title = {w for w in _SUBJECT_WORDS if w in title_low}
    if not in_title:
        return []
    for d in row["details"]:
        low = d.lower()
        # Only when the detail is talking about the same kind of thing
        # (a test/quiz) but names a different subject.
        if not re.search(r"\b(test|quiz|exam)\b", low):
            continue
        in_detail = {w for w in _SUBJECT_WORDS if w in low}
        if in_detail and not (in_detail & in_title):
            return [{
                "check": "row_contradicts_itself",
                "severity": "fail",
                "detail": (f"title says {sorted(in_title)} but the line "
                           f"under it says {sorted(in_detail)}: "
                           f"'{row['title'][:60]}'"),
            }]
    return []


# Markup that leaked into a row title. Two of the seven held 7am letters
# on 2026-08-27 carried one: Ashley Russo shipped a to-do reading
# `jpg" alt="DRESSES For Every Rsvp" width="134" style="display:block;
# height:auto`, and Allison Hamilton shipped `border-radius: background-
# RSVP now`. The writer is reading style and image attributes as if they
# were content. Narrow on purpose — every needle here is a thing that
# only ever appears in markup, never in a sentence a school sends. A row
# about a "background check" says `background check`, not `background-`.
_MARKUP_LEAK_RE = re.compile(
    r'\balt\s*=\s*["\']'
    r'|\bstyle\s*=\s*["\']'
    r'|\b(?:width|height)\s*=\s*["\']?\d'
    r'|border-radius'
    r'|\bbackground-(?:color|image)?\b\s*[:;]?'
    r'|display\s*:\s*(?:block|none|inline)'
    r'|\b\d+px\b'
    r'|&(?:nbsp|amp|quot|#\d+);',
    re.I,
)


def check_markup_in_title(parsed: dict) -> list:
    """A row title carrying HTML/CSS fragments is never a real to-do.

    This is a WRITER defect surfaced, not a classification call: no
    filter can rescue a row whose title is a style attribute, and a
    parent seeing `border-radius: background- RSVP now` on her list
    learns nothing except that we are broken.
    """
    out = []
    for row in parsed.get("rows") or []:
        title = (row.get("title") or "").strip()
        if not title:
            continue
        hit = _MARKUP_LEAK_RE.search(title)
        if not hit:
            continue
        out.append({
            "check": "markup_in_title",
            "severity": "fail",
            "detail": "row title carries markup (%r): %s" % (
                hit.group(0).strip(), title[:90]),
            **_ref(row),
        })
    return out


# A letter with no rows is not a clean letter — it is an ungraded one.
# On 2026-08-27 the held-letter run saved a 200-byte artifact reading
# `<pre>Preview failed: Expecting value: line 1 column 1</pre>` for
# emily.silnicki, and grade_letter returned fails=0 warns=0 rows=0 —
# a perfect scorecard for a letter that was never written.
#
# That is the same defect as the [check-evidence] counter that only
# logged on a cap, and the check outage that returned an empty flag
# list: absence reading as success. A grader that cannot tell "nothing
# wrong" from "nothing to check" will certify every broken build.
_BUILD_FAILURE_RE = re.compile(
    r'preview failed|2\.0 preview failed|traceback \(most recent call last\)',
    re.I,
)


def check_letter_was_built(subject: str, html: str, parsed: dict) -> list:
    """Fail loudly when there is nothing to grade.

    Severity 'fail' on purpose: a caller reading fails==0 as "safe to
    send" must not get that answer for a letter that does not exist.
    """
    body = html or ''
    hit = _BUILD_FAILURE_RE.search(body) or _BUILD_FAILURE_RE.search(subject or '')
    if hit:
        return [{
            "check": "letter_not_built",
            "severity": "fail",
            "detail": "not a letter — the build failed (%r). Nothing was "
                      "graded; this is not a clean result." % hit.group(0)[:60],
        }]
    if not (parsed.get("rows") or []):
        return [{
            "check": "letter_not_built",
            "severity": "fail",
            "detail": "no rows to grade (%d bytes). Nothing was checked; "
                      "this is not a clean result." % len(body),
        }]
    return []


def grade_letter(subject: str, html: str, roster: Optional[list] = None) -> dict:
    """Run every mechanical check. Returns {'findings': [...], 'fails': n,
    'warns': n, 'rows': n}."""
    parsed = parse_letter(html)
    findings = []
    # First: is there anything here at all? Everything below assumes a
    # letter exists, and silently returns nothing when one does not.
    _unbuilt = check_letter_was_built(subject, html, parsed)
    if _unbuilt:
        return {"findings": _unbuilt, "fails": 1, "warns": 0,
                "rows": len(parsed["rows"])}
    findings += check_subject_matches_body(subject, parsed)
    findings += check_preheader_matches_body(parsed)
    findings += check_duplicate_rows(parsed, roster)
    findings += check_repeat_row_id(parsed)
    findings += check_broken_title(parsed)
    findings += check_date_contradiction(parsed)
    findings += check_wrong_kid_pill(parsed, roster)
    findings += check_grade_band_mismatch(parsed, roster)
    findings += check_truncated_titles(parsed)
    findings += check_adult_content(parsed)
    findings += check_context_bullets(parsed)
    findings += check_markup_in_title(parsed)
    return {
        "findings": findings,
        "fails": sum(1 for f in findings if f["severity"] == "fail"),
        "warns": sum(1 for f in findings if f["severity"] == "warn"),
        "rows": len(parsed["rows"]),
    }
