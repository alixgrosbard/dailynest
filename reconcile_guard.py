"""Never-drop guard for the Tier B semantic-reconcile pass.

Why this exists: on 2026-06-07 the semantic-reconcile MERGE step dropped Gabe's
and Celina's birthday parties (both dated that day, both correctly in the DB) from
the founder's digest, and the pass was emergency-killed. Root cause: the merge
filter had no check that two events the AI proposed as "the same" are actually the
same real-world thing. Two DIFFERENT birthday parties on the same day, same
kid-compatibility, no clock-time conflict, looked mergeable -> ``apply_groups``
kept one survivor and the other vanished.

This module is the safety net that makes the fold safe to turn back on:

  1. ``distinctive_conflict(a, b)`` -> two event titles carry markers of DIFFERENT
     real-world instances, so they must never merge. A superset of the
     entity-resolver guard: different week/session numbers, begins-vs-ends, AND
     different party HONOREES ("Gabe's birthday" vs "Celina's birthday").
     ``safe_merge_group(events)`` applies it pairwise across a proposed group.

  2. ``dropped_honorees(before, after)`` -> belt-and-suspenders. After the pass
     runs, every named party honoree present in the input events must still be
     present in the output. If one vanished, the caller rolls the WHOLE pass back
     to the pre-pass state (fail-open). No clever AI proposal can defeat this.

Pure + dependency-light (only the proven honoree extractor from
``logistics_grouping``) so it's unit-testable without the live model.
"""

from __future__ import annotations

import re

from logistics_grouping import event_key   # honoree of a "<Name>'s party" phrase

_NUM = re.compile(r"\d+")
_START_WORDS = ("begin", "start", "first day", "opens", "kickoff")
_END_WORDS = ("ends", "last day", "concludes", "closes", "final day")

# Authorized guard strengthening (2026-06-14, N2): a curated ACTIVITY lexicon +
# the program words it qualifies. "Summer Art Camp" vs "Summer Sports Camp" are
# different real-world camps — same template, different distinctive activity
# RIGHT BEFORE the program word. We key on the activity token IMMEDIATELY before
# camp/class/program/... (not anywhere in the title) precisely so a season or
# generic modifier ("summer camp") and a same-camp-described-differently pair
# ("Performing Arts ... summer camp" vs "musical theater camp") do NOT trip it —
# the P2 canary must still collapse. Conservative: it only refuses MORE merges
# (strengthening), never fewer.
_PROGRAM_WORDS = (r"camp|class|classes|program|programme|league|team|club|"
                  r"lesson|lessons|clinic|academy|workshop|intensive|session")
_ACTIVITY_LEXICON = frozenset({
    "art", "arts", "sport", "sports", "soccer", "dance", "ballet", "science",
    "stem", "chess", "music", "musical", "drama", "theater", "theatre",
    "basketball", "baseball", "football", "volleyball", "tennis", "golf",
    "hockey", "lacrosse", "swim", "swimming", "gymnastics", "cheer",
    "cheerleading", "cooking", "baking", "coding", "robotics", "lego",
    "photography", "film", "writing", "debate", "math", "reading", "language",
    "spanish", "french", "equestrian", "riding", "sailing", "surf", "surfing",
    "ski", "skiing", "climbing", "yoga", "fitness", "karate", "martial",
    "circus", "magic", "guitar", "piano", "band", "orchestra", "choir",
    "vocal", "pottery", "painting", "nature", "adventure", "engineering",
})
_PROGRAM_ACTIVITY_RE = re.compile(
    r"\b(\w+)\s+(?:" + _PROGRAM_WORDS + r")\b", re.I)


def _program_activity(title: str):
    """The curated ACTIVITY token immediately before a program word (camp/class/
    program/...), or None. "Summer Art Camp" -> "art"; "summer camp" -> None
    (season, not an activity); "musical theater camp" -> "theater"."""
    for m in _PROGRAM_ACTIVITY_RE.finditer(title or ""):
        tok = (m.group(1) or "").lower()
        if tok in _ACTIVITY_LEXICON:
            return tok
    return None


def _title(ev) -> str:
    if isinstance(ev, dict):
        return ev.get("title") or ""
    return getattr(ev, "title", "") or ""


def distinctive_conflict(a: str, b: str) -> bool:
    """True when two titles carry markers implying DIFFERENT real-world instances:
    different party honorees, different week/session numbers, or one is a 'begins'
    and the other an 'ends'. These pairs must never be merged."""
    a, b = (a or "").lower(), (b or "").lower()

    # A named party never merges with a different-named party (the Gabe/Celina
    # drop) OR with a non-party item (an appointment). Only same-honoree pairs, or
    # two items that are both un-named, are allowed past this gate. A missed merge
    # just shows two rows; a wrong merge drops one — so we bias toward blocking.
    ha, hb = event_key(a), event_key(b)
    if (ha or hb) and ha != hb:
        return True

    # Different week/session numbers (camp theme days, weekly rows).
    na, nb = set(_NUM.findall(a)), set(_NUM.findall(b))
    if na and nb and na != nb:
        return True

    # One begins, the other ends (camp/session boundaries).
    a_start = any(w in a for w in _START_WORDS)
    a_end = any(w in a for w in _END_WORDS)
    b_start = any(w in b for w in _START_WORDS)
    b_end = any(w in b for w in _END_WORDS)
    if (a_start and b_end and not b_start) or (a_end and b_start and not a_start):
        return True

    # Different ACTIVITY/PROGRAM token (N2, 2026-06-14 authorized strengthening):
    # "Summer Art Camp" vs "Summer Sports Camp" -> different camps, must not
    # merge. Only fires when BOTH titles name a curated activity immediately
    # before the program word AND they differ; a season/generic modifier or a
    # same-camp-worded-differently pair yields None and passes (P2 canary safe).
    pa, pb = _program_activity(a), _program_activity(b)
    if pa and pb and pa != pb:
        return True

    return False


def description_honoree_conflict(title: str, description: str) -> bool:
    """True when a TITLE and a candidate DESCRIPTION name DIFFERENT party
    honorees ("Ainsley's 6th Birthday Party" vs "Bowling party for Max's 6th
    birthday") — the 2026-06-11 beckykatzdavis wrong-merge-in-disguise, where
    the "richer description wins" adoption paths grafted one party's body onto
    another party's kept title.

    Deliberately NARROWER than :func:`distinctive_conflict`: only the honoree
    marker applies title-vs-prose. The week/session-number and begins/ends
    markers are routine in descriptions (dates, clock times, "last day to
    RSVP") and would over-block legitimate enrichment. And unlike the merge
    gate, a ONE-SIDED honoree never blocks: a party row's description may
    legitimately not re-name the honoree, and a generic-titled party event
    often names its honoree ONLY in the description (the cross-bin fold
    case) — both must keep flowing."""
    ht = event_key(title or "")
    hd = event_key(description or "")
    return bool(ht and hd and ht != hd)


def safe_merge_group(events) -> bool:
    """False if ANY pair in a proposed merge group carries a distinctive conflict.
    A single conflicting pair poisons the whole group (we never merge a set that
    mixes distinct real-world events)."""
    titles = [_title(e) for e in events]
    for i in range(len(titles)):
        for j in range(i + 1, len(titles)):
            if distinctive_conflict(titles[i], titles[j]):
                return False
    return True


def _honorees(events) -> set:
    return {h for h in (event_key(_title(e)) for e in events) if h}


def dropped_honorees(before_events, after_events) -> set:
    """Named party honorees present BEFORE the pass but missing AFTER. A non-empty
    result means a real party vanished and the caller must roll the pass back.
    Un-honored merges (vague appointment + specific appointment) carry no honoree,
    so a legitimate duplicate-removal never trips this."""
    return _honorees(before_events) - _honorees(after_events)
