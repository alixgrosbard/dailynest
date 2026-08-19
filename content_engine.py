"""
Weekly content engine — one timely SEO post, handed to Alix.

The old Sunday job drafted the next numbered Queued row. That queue is
empty, and a dozen Ready/Approved drafts sit in Notion while Growth
Decisions piles up more. Alix has to remember to go hunting. This module
picks ONE post for this week and emails it.

Pick order (stop at the first hit):
  1. A Blog posts row that is in season and already drafted (Approved or
     Ready for Review). Do not write another draft while these sit.
  2. An Approved Growth Decisions row in SEO/Content or Competitor that
     is not already in the blog pipeline. Stage the scout draft as-is.
  3. A seasonal calendar gap with no matching draft or live post. Create
     a Blog posts row with guidance and run the production drafter.
  4. An evergreen Approved/Ready row, so the stagger keeps moving.
  5. Nothing — email a quiet "queue is empty" note only on the Sunday run.

Never publishes. Alix still taps Approve / Publish. Kill switch
CONTENT_ENGINE_ENABLED (unset = on). Sunset: delete the old
draft_next_post-only Sunday path once this has run two clean weeks.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import pytz


# Same IDs as blog_drafter — duplicated so this module can load without
# pulling Anthropic / notion-client (the weekly picker is mostly pure).
BLOG_POSTS_DATABASE_ID = "524287e64eca44aea3e08dbc0ac2b3fd"
TITLE_NUMBER_RE = re.compile(r"^\s*(\d+)\.")
KNOWN_STATUSES = [
    "Queued", "Draft Next", "Drafting", "Ready for Review",
    "Approved", "Scheduled", "Published", "Blocked",
]


GROWTH_DECISIONS_DATABASE_ID = "dbda13a3f2e54c32bb54b435ae71bf5d"

DASHBOARD_TZ = pytz.timezone("America/New_York")

# Unset = on. Set to 0/false/no/off to fall back to the old draft-next job.
_OFFISH = frozenset({"0", "false", "no", "off"})

GROWTH_BLOG_LANES = frozenset({"SEO/Content", "Competitor"})
SHIPPABLE = frozenset({"Approved", "Ready for Review"})
SKIP_STATUSES = frozenset({"Published", "Blocked"})

FOUNDER_HANDS_ON_RE = re.compile(
    r"cannot be fully automated|alix writes|finished-by-alix|"
    r"needs alix'?s hands|first-person founder",
    re.I,
)

STOPWORDS = frozenset({
    "the", "a", "an", "for", "and", "or", "vs", "to", "of", "in", "your",
    "you", "is", "it", "on", "with", "from", "this", "that", "how",
})

EVENT_THIS_WEEKS_PICK = "this_weeks_pick"
MIDWEEK_NUDGE_DAYS = 3

TARGET_WORD_COUNT = "900-1200"


def content_engine_enabled() -> bool:
    """Kill switch. Unset/empty = ON. 0/false/no/off = off."""
    raw = (os.environ.get("CONTENT_ENGINE_ENABLED") or "").strip().lower()
    return raw not in _OFFISH


def _normalize_status(value: Optional[str]) -> str:
    if not value:
        return "Unknown"
    cleaned = value.strip().split("(")[0].strip().lower()
    for status in KNOWN_STATUSES:
        if cleaned == status.lower():
            return status
    return value.strip().split("(")[0].strip() or "Unknown"


def _sorted_by_number(rows: List[Dict]) -> List[Dict]:
    def key(row: Dict) -> int:
        m = TITLE_NUMBER_RE.match(row.get("title") or "")
        return int(m.group(1)) if m else 9999
    return sorted(rows, key=key)


def _default_drafter():
    from blog_drafter import draft_blog_post
    return draft_blog_post


# ---------------------------------------------------------------------------
# Seasonal SEO calendar (working parents, kids 5-12, NYC/LA/DC suburbs)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Moment:
    id: str
    title: str
    start: Tuple[int, int]  # (month, day) inclusive
    end: Tuple[int, int]
    keywords: Tuple[str, ...]
    seo: Tuple[str, ...]
    layer: str
    priority: str
    guidance: str


def _g(role: str, include: str, avoid: str) -> str:
    return (
        f"## Strategic role\n{role}\n\n"
        f"## What to include\n{include}\n\n"
        f"## What to avoid\n{avoid}\n"
    )


SEASONAL_MOMENTS: Tuple[Moment, ...] = (
    Moment(
        id="back_to_school_apps",
        title="Best back-to-school apps for parents this year",
        start=(8, 1), end=(9, 20),
        keywords=("back to school", "back-to-school", "bts", "school apps",
                  "family organizer", "best apps"),
        seo=("best back to school apps for parents",
             "school organization apps 2026"),
        layer="Distribution", priority="High",
        guidance=_g(
            "Catch the August/September search spike for school-organization apps. "
            "Honest roundup. DailyNest last, after the comparison is earned.",
            "Name the real apps parents are comparing (Cozi, Skylight, ClassDojo, "
            "a family calendar). Sort by kid vs dump-into-one-stream. One screenshot-test scene.",
            "Do not trash competitors. Do not invent pricing. No 'AI-powered' filler.",
        ),
    ),
    Moment(
        id="school_app_overload",
        title="Your school switched to a parent app. Your inbox got louder.",
        start=(8, 1), end=(9, 30),
        keywords=("parentsquare", "classdojo", "seesaw", "bloomz", "talkingpoints",
                  "school app", "too many notifications"),
        seo=("ParentSquare too many notifications",
             "ClassDojo too many notifications",
             "how to stop school app emails"),
        layer="Symptom", priority="High",
        guidance=_g(
            "Every August a wave of parents is force-enrolled in a school app "
            "and googles how to make it stop. Rank for that query with a useful settings guide.",
            "Walk through what actually changed, what she can mute, and what still "
            "lands in email. Mention ParentSquare and ClassDojo by name if they fit.",
            "Do not pretend DailyNest replaces the school app. Do not invent menu paths "
            "— mark anything unverified with [verify].",
        ),
    ),
    Moment(
        id="first_week_overload",
        title="The first week of school emails is a different kind of loud",
        start=(8, 10), end=(9, 25),
        keywords=("first week", "first day", "supply list", "curriculum night",
                  "too many school emails", "inbox got louder"),
        seo=("too many emails from school",
             "overwhelmed by school emails",
             "first week of school emails"),
        layer="Symptom", priority="High",
        guidance=_g(
            "The first two weeks of school are when she feels the product before "
            "she knows the name. Validate the pile. Offer a way to read it once.",
            "A real Monday morning scene. Supply list, picture day, the form due Friday. "
            "Gmail labels are not the fix.",
            "No productivity-guru tone. No 'just filter them'. DailyNest is the last paragraph.",
        ),
    ),
    Moment(
        id="fall_sports",
        title="Fall sports signup is in your inbox, not on the fridge",
        start=(8, 15), end=(9, 30),
        keywords=("fall sports", "soccer signup", "rec league", "team snap",
                  "sports registration"),
        seo=("kids sports signup deadline",
             "how to keep track of kids activities schedule"),
        layer="Symptom", priority="Medium",
        guidance=_g(
            "Activity registration hides in forwarded emails and team apps. "
            "This is the extracurricular cluster from the SEO plan.",
            "One kid, two sports, a deadline that lived in an email from last Tuesday. "
            "The calendar on the wall cannot see it.",
            "Do not turn this into a sports-parenting essay. Stay on the inbox.",
        ),
    ),
    Moment(
        id="picture_day",
        title="Picture day was in an email you filed as 'later'",
        start=(9, 1), end=(10, 20),
        keywords=("picture day", "school photos", "photo day"),
        seo=("forgot about school event",
             "school picture day reminder"),
        layer="Symptom", priority="Medium",
        guidance=_g(
            "Picture day is the screenshot-test event. Tiny, dated, easy to miss, "
            "and she feels it when she does.",
            "The email, the outfit, the sibling who has it a different day. "
            "Why a calendar reminder she had to type herself fails.",
            "No shaming. DailyNest mentioned once, late.",
        ),
    ),
    Moment(
        id="halloween",
        title="The Halloween email thread is already longer than the costume",
        start=(10, 1), end=(10, 31),
        keywords=("halloween", "costume", "trunk or treat", "parade"),
        seo=("school halloween emails",
             "halloween parade school reminder"),
        layer="Symptom", priority="Medium",
        guidance=_g(
            "October is a cluster of dated, kid-specific emails (parade, costume "
            "theme, allergy-safe treats). Timely search + shareable scene.",
            "One classroom with a theme, one after-school with a different one, "
            "a form for the class party. Keep it short.",
            "No costume roundup. No product dump in the middle.",
        ),
    ),
    Moment(
        id="conferences",
        title="Parent-teacher conferences live in three different emails",
        start=(10, 1), end=(11, 20),
        keywords=("parent teacher", "conference", "conferences", "ptc"),
        seo=("parent teacher conference reminder",
             "how to not miss school deadlines"),
        layer="Symptom", priority="Medium",
        guidance=_g(
            "Conference signup is a classic missed-deadline search. Two kids, "
            "two buildings, one overlapping slot.",
            "The SignUpGenius, the portal, the teacher who emailed a different link. "
            "What she actually needs the night before.",
            "Do not write a 'how to prepare for conferences' parenting guide.",
        ),
    ),
    Moment(
        id="thanksgiving_week",
        title="Thanksgiving week is when the school emails get weird",
        start=(11, 10), end=(11, 30),
        keywords=("thanksgiving", "early dismissal", "half day", "holiday week"),
        seo=("thanksgiving school schedule",
             "early dismissal emails"),
        layer="Symptom", priority="Low",
        guidance=_g(
            "Short week, early dismissals, the leftover that is actually childcare. "
            "A dated logistics post that search still wants in November.",
            "Wednesday early pickup, no after-school, the bus that does not run. "
            "One working-parent scene.",
            "No recipe content. No gratitude-list filler.",
        ),
    ),
    Moment(
        id="winter_break",
        title="Winter break childcare is hiding in a December newsletter",
        start=(11, 20), end=(12, 20),
        keywords=("winter break", "holiday break", "childcare", "camp over break"),
        seo=("winter break childcare",
             "school winter break schedule"),
        layer="Symptom", priority="High",
        guidance=_g(
            "Working parents search this in November/December. Coverage dates "
            "are in a PDF newsletter. 30-day notice is the product job.",
            "When school is closed, what after-school does, the camp that still "
            "needs a form. Keep it practical.",
            "Do not invent district calendars. Speak to the email, not the district site.",
        ),
    ),
    Moment(
        id="new_year_inbox",
        title="January is not a fresh start. The school emails never stopped.",
        start=(1, 2), end=(1, 31),
        keywords=("new year", "january", "fresh start", "organize school"),
        seo=("how to organize school emails",
             "how to keep track of school emails"),
        layer="Distribution", priority="Medium",
        guidance=_g(
            "New-year organization searches. She does not need another system. "
            "She needs the pile read.",
            "Why Gmail filters and a new family app both fail in week one. "
            "The permission slip that already came.",
            "No New Year resolution framing. No 'reset your morning routine'.",
        ),
    ),
    Moment(
        id="camp_research",
        title="Camp research starts in January. The emails start in March.",
        start=(1, 15), end=(3, 1),
        keywords=("camp research", "summer camp", "camp fair", "camp brochure"),
        seo=("when to start looking at summer camps",
             "summer camp research"),
        layer="Symptom", priority="Medium",
        guidance=_g(
            "Camp is a DailyNest-native season. January is research, March is panic. "
            "This post is the early, calm one.",
            "Brochures in email, sibling sessions that do not overlap, the waitlist "
            "that opened last Tuesday.",
            "Do not rank camps. Do not pretend we book them.",
        ),
    ),
    Moment(
        id="camp_registration",
        title="Summer camp registration is due and the email is from February",
        start=(2, 15), end=(4, 15),
        keywords=("camp registration", "camp signup", "camp deadline",
                  "summer camp registration"),
        seo=("summer camp registration deadline",
             "forgot camp signup"),
        layer="Symptom", priority="Critical",
        guidance=_g(
            "This is the highest-intent seasonal search of the year for this "
            "audience. A missed camp deadline is a childcare crisis.",
            "The date that lived in a January newsletter. Two kids, two camps, "
            "one deposit. What 'I thought I signed up' actually looks like.",
            "No camp-ranking list. DailyNest last. No fake urgency.",
        ),
    ),
    Moment(
        id="spring_break",
        title="Spring break is on the school calendar. The coverage plan is not.",
        start=(3, 1), end=(4, 15),
        keywords=("spring break", "april break", "break camp"),
        seo=("spring break childcare",
             "school spring break schedule"),
        layer="Symptom", priority="Medium",
        guidance=_g(
            "Same job as winter break, different month. Coverage planning "
            "needs notice, and the dates arrived in a PDF.",
            "Closed days, the camp that still wants a form, the early dismissal "
            "on the Friday before.",
            "Do not write a travel guide.",
        ),
    ),
    Moment(
        id="end_of_year",
        title="Field day, the yearbook form, and eight other May emails",
        start=(5, 1), end=(6, 15),
        keywords=("field day", "yearbook", "last day of school", "moving up",
                  "end of year"),
        seo=("end of school year emails",
             "field day school reminder"),
        layer="Symptom", priority="Medium",
        guidance=_g(
            "May is a pile of one-off dated items. The screenshot test lives here.",
            "Field day shirt color, yearbook order, the moving-up ceremony that "
            "is only for one grade. Two kids, two schools.",
            "No 'savor the moment' closer. Stay on the logistics.",
        ),
    ),
    Moment(
        id="summer_logistics",
        title="Camp started. The packing list was in an email from May.",
        start=(5, 15), end=(7, 15),
        keywords=("camp packing", "camp logistics", "first day of camp",
                  "bus to camp"),
        seo=("summer camp packing list email",
             "camp bus schedule"),
        layer="Symptom", priority="Medium",
        guidance=_g(
            "Once camp starts the emails do not stop — buses, labeled clothes, "
            "early pickup Fridays. Parents still search this in June.",
            "The PDF packing list, the bus that changed stops, the no-nut notice. "
            "Keep it to the inbox, not parenting advice.",
            "Do not recap last summer. No packing-list affiliate links.",
        ),
    ),
)


# ---------------------------------------------------------------------------
# Pick
# ---------------------------------------------------------------------------

@dataclass
class Pick:
    action: str  # review | publish | stage | draft | none
    title: str
    why: str
    page_id: Optional[str] = None
    page_url: Optional[str] = None
    status: Optional[str] = None
    moment_id: Optional[str] = None
    source: str = "pipeline"  # pipeline | growth | calendar | none
    growth_page_id: Optional[str] = None
    guidance: Optional[str] = None
    layer: Optional[str] = None
    priority: Optional[str] = None
    score: float = 0.0
    extra: Dict = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Matching / scoring (pure — this is what the tests pin)
# ---------------------------------------------------------------------------

def _md(d: date) -> Tuple[int, int]:
    return (d.month, d.day)


def in_window(today: date, start: Tuple[int, int], end: Tuple[int, int]) -> bool:
    t = _md(today)
    if start <= end:
        return start <= t <= end
    return t >= start or t <= end


def active_moments(today: date, moments: Sequence[Moment] = SEASONAL_MOMENTS) -> List[Moment]:
    return [m for m in moments if in_window(today, m.start, m.end)]


def days_left_in_window(today: date, moment: Moment) -> int:
    """Days until the window ends, walking forward (handles year wrap)."""
    year = today.year
    end = date(year, moment.end[0], moment.end[1])
    if end < today:
        end = date(year + 1, moment.end[0], moment.end[1])
    return (end - today).days


def _norm(text: str) -> str:
    text = (text or "").lower().replace("&", " and ")
    text = re.sub(r"^\s*\d+\.\s*", "", text)
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return " ".join(text.split())


def _tokens(text: str) -> set:
    raw = {t for t in _norm(text).split() if t and t not in STOPWORDS}
    folded = set()
    for t in raw:
        folded.add(t)
        if len(t) > 3 and t.endswith("s"):
            folded.add(t[:-1])
    return folded


def titles_overlap(a: str, b: str, threshold: float = 0.45) -> bool:
    """True when two titles are about the same piece (pipeline vs Growth)."""
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return False
    shared = ta & tb
    if not shared:
        return False
    if ta == tb:
        return True
    # A distinctive name (ParentSquare, ClassDojo, Skylight) is enough.
    if any(len(t) >= 8 for t in shared):
        return True
    return len(shared) / len(ta | tb) >= threshold


def _haystack(row: Dict) -> str:
    props = row.get("properties") or {}
    bits = [
        row.get("title") or "",
        props.get("Notes") or "",
        props.get("Title") or "",
    ]
    return " ".join(str(b) for b in bits if b)


def row_matches_moment(row: Dict, moment: Moment) -> bool:
    hay = _norm(_haystack(row))
    return any(_norm(k) in hay for k in moment.keywords)


def live_covers_moment(moment: Moment, live_titles: Sequence[str]) -> bool:
    for title in live_titles:
        hay = _norm(title)
        if any(_norm(k) in hay for k in moment.keywords):
            return True
        if titles_overlap(moment.title, title, threshold=0.4):
            return True
    return False


def _priority_weight(value: Optional[str]) -> int:
    return {"Critical": 15, "High": 10, "Medium": 5, "Low": 0}.get(value or "", 0)


def _status_weight(status: str) -> int:
    # Approved is one tap from live, so it beats a Ready in-season twin.
    return {"Approved": 40, "Ready for Review": 18, "Draft Next": 8, "Queued": 4}.get(status, 0)


def is_founder_hands_on(row: Dict) -> bool:
    notes = (row.get("properties") or {}).get("Notes") or ""
    title = row.get("title") or ""
    return bool(FOUNDER_HANDS_ON_RE.search(f"{title}\n{notes}"))


def pipeline_status(row: Dict) -> str:
    return _normalize_status((row.get("properties") or {}).get("Status"))


def score_row(row: Dict, moments: Sequence[Moment], today: date) -> Tuple[float, Optional[Moment]]:
    """Higher is more worth handing Alix this week. Hands-on / skip statuses → 0."""
    status = pipeline_status(row)
    if status in SKIP_STATUSES or is_founder_hands_on(row):
        return 0.0, None
    matched = [m for m in moments if row_matches_moment(row, m)]
    in_season = [m for m in matched if in_window(today, m.start, m.end)]
    best = None
    season_bonus = 0.0
    keyword_hits = 0
    hay = _norm(_haystack(row))
    if in_season:
        best = min(in_season, key=lambda m: days_left_in_window(today, m))
        season_bonus = 50 + max(0, 20 - days_left_in_window(today, best)) * 0.4
        keyword_hits = sum(
            1 for m in in_season for k in m.keywords if _norm(k) in hay
        )
    elif matched:
        best = matched[0]
    props = row.get("properties") or {}
    score = (
        _status_weight(status)
        + _priority_weight(props.get("Priority"))
        + season_bonus
        + 8 * len(in_season)
        + 4 * keyword_hits
    )
    return score, best


def next_title_number(rows: Sequence[Dict]) -> int:
    highest = 0
    for row in rows:
        m = TITLE_NUMBER_RE.match(row.get("title") or "")
        if m:
            highest = max(highest, int(m.group(1)))
    return highest + 1


def _live_titles() -> List[str]:
    try:
        from blog_posts import get_all_posts
        return [p.get("title") or "" for p in get_all_posts()]
    except Exception:
        return []


def pick_from_pipeline(
    rows: Sequence[Dict],
    today: date,
    moments: Sequence[Moment] = SEASONAL_MOMENTS,
) -> Optional[Pick]:
    """Best in-season shippable row, or None if the pile has no timely draft."""
    active = active_moments(today, moments)
    scored: List[Tuple[float, Dict, Optional[Moment]]] = []
    for row in rows:
        status = pipeline_status(row)
        if status not in SHIPPABLE:
            continue
        score, moment = score_row(row, moments, today)
        if score <= 0 or moment is None or moment not in active:
            continue
        scored.append((score, row, moment))
    if not scored:
        return None
    scored.sort(key=lambda t: t[0], reverse=True)
    score, row, moment = scored[0]
    status = pipeline_status(row)
    action = "publish" if status == "Approved" else "review"
    why = (
        f"{moment.title} is in season through "
        f"{moment.end[0]}/{moment.end[1]}. This draft is already "
        f"{status.lower()}."
    )
    return Pick(
        action=action,
        title=row.get("title") or "",
        why=why,
        page_id=row.get("id"),
        page_url=row.get("url"),
        status=status,
        moment_id=moment.id,
        source="pipeline",
        layer=(row.get("properties") or {}).get("Layer"),
        priority=(row.get("properties") or {}).get("Priority"),
        score=score,
    )


def pick_evergreen(
    rows: Sequence[Dict],
    today: date,
    moments: Sequence[Moment] = SEASONAL_MOMENTS,
) -> Optional[Pick]:
    """Approved first, then Ready — keep the stagger moving when nothing is in season."""
    candidates = []
    for row in rows:
        status = pipeline_status(row)
        if status not in SHIPPABLE or is_founder_hands_on(row):
            continue
        score, _moment = score_row(row, moments, today)
        if _status_weight(status) <= 0:
            continue
        # Prefer Approved over Ready even if Ready had a stale seasonal leftover.
        rank = (1 if status == "Approved" else 0, score)
        candidates.append((rank, row, status))
    if not candidates:
        return None
    candidates.sort(key=lambda t: t[0], reverse=True)
    _rank, row, status = candidates[0]
    action = "publish" if status == "Approved" else "review"
    return Pick(
        action=action,
        title=row.get("title") or "",
        why="Nothing in season is ready, so this is the next draft already sitting in the pile.",
        page_id=row.get("id"),
        page_url=row.get("url"),
        status=status,
        source="pipeline",
        layer=(row.get("properties") or {}).get("Layer"),
        priority=(row.get("properties") or {}).get("Priority"),
        extra={"evergreen": True},
    )


def unmatched_growth_rows(
    growth_rows: Sequence[Dict],
    blog_rows: Sequence[Dict],
) -> List[Dict]:
    """Approved SEO/Competitor Growth rows that are not already a blog post."""
    blog_titles = [r.get("title") or "" for r in blog_rows]
    out = []
    for row in growth_rows:
        props = row.get("properties") or {}
        if (props.get("Status") or "") != "Approved":
            continue
        if (props.get("Lane") or "") not in GROWTH_BLOG_LANES:
            continue
        name = row.get("title") or props.get("Name") or ""
        if any(titles_overlap(name, bt) for bt in blog_titles):
            continue
        out.append(row)
    return out


def calendar_gap(
    today: date,
    blog_rows: Sequence[Dict],
    live_titles: Optional[Sequence[str]] = None,
    moments: Sequence[Moment] = SEASONAL_MOMENTS,
) -> Optional[Moment]:
    """First active moment with no matching pipeline row and no live post."""
    live = list(live_titles) if live_titles is not None else _live_titles()
    usable = [
        r for r in blog_rows
        if pipeline_status(r) not in SKIP_STATUSES and not is_founder_hands_on(r)
    ]
    for moment in active_moments(today, moments):
        if any(row_matches_moment(r, moment) for r in usable):
            continue
        if live_covers_moment(moment, live):
            continue
        return moment
    return None


def choose_pick(
    blog_rows: Sequence[Dict],
    growth_rows: Sequence[Dict],
    today: date,
    live_titles: Optional[Sequence[str]] = None,
    moments: Sequence[Moment] = SEASONAL_MOMENTS,
) -> Pick:
    """Pure decision. No I/O. The weekly run applies this pick."""
    seasonal = pick_from_pipeline(blog_rows, today, moments)
    if seasonal:
        return seasonal

    unmatched = unmatched_growth_rows(growth_rows, blog_rows)
    if unmatched:
        # Prefer rows whose name matches an active moment; otherwise first Approved.
        active = active_moments(today, moments)
        ranked = []
        for row in unmatched:
            name = row.get("title") or ""
            hay = _norm(name + " " + ((row.get("properties") or {}).get("Reason") or ""))
            hits = sum(1 for m in active for k in m.keywords if _norm(k) in hay)
            ranked.append((hits, row))
        ranked.sort(key=lambda t: t[0], reverse=True)
        row = ranked[0][1]
        props = row.get("properties") or {}
        return Pick(
            action="stage",
            title=row.get("title") or "",
            why=(
                "This is sitting approved in Growth Decisions and is not in the "
                "blog pipeline yet. Staging the scout draft — no new write."
            ),
            page_id=row.get("id"),
            page_url=row.get("url"),
            status="Approved",
            source="growth",
            growth_page_id=row.get("id"),
            layer="Trust" if props.get("Lane") == "Competitor" else "Distribution",
            priority="High" if props.get("Effort") == "Low" else "Medium",
            extra={"lane": props.get("Lane"), "reason": props.get("Reason") or ""},
        )

    gap = calendar_gap(today, blog_rows, live_titles, moments)
    if gap:
        return Pick(
            action="draft",
            title=gap.title,
            why=f"{gap.title} is in season and we have nothing drafted for it.",
            moment_id=gap.id,
            source="calendar",
            guidance=gap.guidance,
            layer=gap.layer,
            priority=gap.priority,
            extra={"seo": list(gap.seo)},
        )

    evergreen = pick_evergreen(blog_rows, today, moments)
    if evergreen:
        return evergreen

    return Pick(
        action="none",
        title="",
        why="Nothing in the pile, nothing approved in Growth Decisions, and no seasonal gap.",
        source="none",
    )


# ---------------------------------------------------------------------------
# Apply (I/O). Callers inject Notion / drafter / mailer in tests.
# ---------------------------------------------------------------------------

def _today(now: Optional[datetime] = None) -> date:
    now = now or datetime.now(DASHBOARD_TZ)
    if now.tzinfo is None:
        now = DASHBOARD_TZ.localize(now)
    return now.astimezone(DASHBOARD_TZ).date()


def _layer_for_growth(pick: Pick) -> str:
    return pick.layer or "Distribution"


def stage_growth_row(notion, pick: Pick, blog_rows: Sequence[Dict]) -> Dict:
    """Copy an Approved Growth Decisions draft into Blog posts as Ready for Review."""
    number = next_title_number(blog_rows)
    title = f"{number}. {pick.title}"
    body = ""
    try:
        body = notion.get_page_content(pick.growth_page_id or pick.page_id)
    except Exception as e:
        print(f"[content_engine] Could not read Growth Decisions body: {e}")
    reason = (pick.extra or {}).get("reason") or ""
    guidance = (
        "## Strategic role\n"
        "Staged from Growth Decisions. Scout draft carried over — do not re-draft.\n\n"
        f"## Why this week\n{pick.why}\n"
    )
    if reason:
        guidance += f"\n## Reason (from Growth Decisions)\n{reason}\n"
    today = datetime.now(DASHBOARD_TZ).strftime("%Y-%m-%d")
    children = guidance
    if body.strip():
        children += f"\n---\n## Current Draft ({today})\n\n{body.strip()}\n"
    created = notion.create_database_page(
        BLOG_POSTS_DATABASE_ID,
        properties={
            "Title": title,
            "Status": "Ready for Review",
            "Layer": _layer_for_growth(pick),
            "Priority": pick.priority or "High",
            "Target word count": TARGET_WORD_COUNT,
            "Notes": (
                "Staged from Growth Decisions. Scout draft carried over, "
                "do not re-draft."
            ),
        },
        markdown=children,
    )
    return created


def draft_calendar_row(notion, pick: Pick, blog_rows: Sequence[Dict],
                       drafter: Optional[Callable] = None) -> Dict:
    number = next_title_number(blog_rows)
    title = f"{number}. {pick.title}"
    seo = pick.extra.get("seo") or []
    seo_line = ", ".join(seo) if seo else ""
    markdown = pick.guidance or ""
    if seo_line:
        markdown += f"\n## SEO queries\n{seo_line}\n"
    created = notion.create_database_page(
        BLOG_POSTS_DATABASE_ID,
        properties={
            "Title": title,
            "Status": "Draft Next",
            "Layer": pick.layer or "Symptom",
            "Priority": pick.priority or "Medium",
            "Target word count": TARGET_WORD_COUNT,
            "Notes": f"Created by the weekly content engine ({pick.moment_id}).",
        },
        markdown=markdown,
    )
    drafter = drafter or _default_drafter()
    result = drafter(
        {"id": created["id"], "title": created.get("title") or title,
         "url": created.get("url", "")},
        notion=notion,
    )
    created["draft_result"] = result
    return created


def _send_pick_email(pick: Pick, mailer=None) -> str:
    mailer = mailer or _default_mailer
    try:
        mailer(pick)
        return "sent"
    except Exception as e:
        print(f"[content_engine] Email failed: {e}")
        return f"failed: {e}"


def _default_mailer(pick: Pick) -> None:
    from notifications import send_this_weeks_post_email
    send_this_weeks_post_email(pick)


def _log_pick(db, pick: Pick, notes: str) -> None:
    if db is None:
        return
    try:
        db.insert_draft_event(
            blog_page_id=pick.page_id or pick.moment_id or "none",
            blog_title=pick.title or "(none)",
            event_type=EVENT_THIS_WEEKS_PICK,
            notes=notes,
        )
    except Exception as e:
        print(f"[content_engine] draft_event log failed: {e}")


def run_weekly_engine(
    notion=None,
    db=None,
    today: Optional[date] = None,
    mailer=None,
    drafter: Optional[Callable] = None,
    live_titles: Optional[Sequence[str]] = None,
    allow_write: bool = True,
) -> Dict:
    """
    Sunday job. Picks this week's post, stages/drafts if needed, emails Alix.

    allow_write=False is a dry run (dashboard / tests).
    """
    today = today or _today()
    if notion is None:
        from notion_api import NotionClient
        notion = NotionClient()

    blog_rows = _sorted_by_number(notion.query_database_pages(BLOG_POSTS_DATABASE_ID))
    try:
        growth_rows = notion.query_database_pages(GROWTH_DECISIONS_DATABASE_ID)
    except Exception as e:
        print(f"[content_engine] Growth Decisions unread: {e}")
        growth_rows = []

    pick = choose_pick(blog_rows, growth_rows, today, live_titles)
    applied = None

    if allow_write and pick.action == "stage":
        created = stage_growth_row(notion, pick, blog_rows)
        pick.page_id = created["id"]
        pick.page_url = created.get("url")
        pick.title = created.get("title") or pick.title
        pick.status = "Ready for Review"
        pick.action = "review"
        applied = "staged"
    elif allow_write and pick.action == "draft":
        created = draft_calendar_row(notion, pick, blog_rows, drafter=drafter)
        pick.page_id = created["id"]
        pick.page_url = created.get("url")
        pick.title = created.get("title") or pick.title
        pick.status = "Ready for Review"
        pick.action = "review"
        applied = "drafted"

    email_status = "skipped"
    if allow_write:
        email_status = _send_pick_email(pick, mailer=mailer)
        _log_pick(db, pick, f"action={pick.action} applied={applied} email={email_status}")

    return {
        "status": "ok",
        "action": pick.action,
        "applied": applied,
        "title": pick.title,
        "why": pick.why,
        "page_id": pick.page_id,
        "page_url": pick.page_url,
        "source": pick.source,
        "moment_id": pick.moment_id,
        "email": email_status,
    }


def maybe_midweek_nudge(
    notion=None,
    db=None,
    today: Optional[date] = None,
    mailer=None,
    now: Optional[datetime] = None,
) -> Dict:
    """
    Daily job add-on. If the dated publish-reminder had nothing to send,
    and we have not emailed this week's pick in MIDWEEK_NUDGE_DAYS, send
    it again. Never drafts. Never hits Claude.
    """
    today = today or _today(now)
    if db is not None:
        try:
            if db.has_recent_draft_event(EVENT_THIS_WEEKS_PICK, days=MIDWEEK_NUDGE_DAYS):
                return {"status": "skipped", "reason": "picked recently"}
        except Exception as e:
            print(f"[content_engine] has_recent_draft_event failed: {e}")

    if notion is None:
        from notion_api import NotionClient
        notion = NotionClient()
    blog_rows = _sorted_by_number(notion.query_database_pages(BLOG_POSTS_DATABASE_ID))
    try:
        growth_rows = notion.query_database_pages(GROWTH_DECISIONS_DATABASE_ID)
    except Exception:
        growth_rows = []

    pick = choose_pick(blog_rows, growth_rows, today)
    if pick.action in ("none", "draft", "stage"):
        # Midweek does not create work. If the pile is empty, wait for Sunday.
        return {"status": "skipped", "reason": f"no shippable pick ({pick.action})"}

    email_status = _send_pick_email(pick, mailer=mailer)
    _log_pick(db, pick, f"midweek action={pick.action} email={email_status}")
    return {
        "status": "ok",
        "action": pick.action,
        "title": pick.title,
        "why": pick.why,
        "page_id": pick.page_id,
        "page_url": pick.page_url,
        "email": email_status,
        "nudge": True,
    }


def pick_for_dashboard(blog_rows: Sequence[Dict], today: Optional[date] = None) -> Optional[Dict]:
    """Cheap read for /admin. Pipeline only — no Growth Decisions extra fetch."""
    today = today or _today()
    pick = pick_from_pipeline(blog_rows, today) or pick_evergreen(blog_rows, today)
    if not pick or pick.action == "none":
        return None
    return {
        "action": pick.action,
        "title": pick.title,
        "why": pick.why,
        "id": pick.page_id,
        "url": pick.page_url,
        "status": pick.status,
        "source": pick.source,
    }
