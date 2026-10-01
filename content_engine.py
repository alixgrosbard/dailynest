"""
Weekly content engine — one growth play, written fresh, with Instagram.

Thinks like a new head of growth, not a queue processor. Unpublished
Luckie/scout drafts stay in Notion. We do not keep serving them.

Each Sunday:
  1. What would a suburban mom of kids 5-12 screenshot, save, or search
     this week?
  2. Dedup against LIVE posts only (blog_posts.py), not the Ready pile.
  3. Write a fresh draft in Luckie voice.
  4. Hand Alix the blog AND a cream-tile Instagram carousel.

Growth Decisions is a FRESH signal (last 14 days, Competitor or Press).
We never paste an old scout body.

Alix's Blog board is the decision, same handshake as Cursor Tasks.
Drag to Draft this → we write that row. Drag to Publish this → we
put it on the site within minutes (GitHub commit plus a database overlay
so we do not wait for a batched ship). Drag to Publish on schedule →
Sunday / midweek nudge only; nothing goes live until you drag it to
Publish this.
Sunday still picks a seasonal play only if she has not dragged Draft this
and we have not already handed her a post this week.

The daily job also drops new timely cards into Ideas (seasonal window
or a fresh Competitor/Press signal). It does not write them until she
drags Draft this, or Sunday picks one. Parked cards are not re-added.

Never publishes unless she dragged Publish this (or taps Publish on
/admin). Publish on schedule is a nudge, not a publish. Kill switch
CONTENT_ENGINE_ENABLED (unset = on). Drag-to-live tick is
BLOG_PUBLISH_NOW_ENABLED (default off).
Sunset: delete the legacy draft-next Sunday path once this has run two
clean weeks, or keep as a never-send kill switch.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import pytz


BLOG_POSTS_DATABASE_ID = "524287e64eca44aea3e08dbc0ac2b3fd"
TITLE_NUMBER_RE = re.compile(r"^\s*(\d+)\.")
KNOWN_STATUSES = [
    "Queued", "Draft Next", "Drafting", "Ready for Review",
    "Approved", "Scheduled", "Published", "Blocked",
]

GROWTH_DECISIONS_DATABASE_ID = "dbda13a3f2e54c32bb54b435ae71bf5d"

DASHBOARD_TZ = pytz.timezone("America/New_York")

_OFFISH = frozenset({"0", "false", "no", "off"})

SKIP_STATUSES = frozenset({"Published", "Blocked"})
SIGNAL_LANES = frozenset({"Competitor", "Press"})
DEAD_SIGNAL = frozenset({"Killed", "Shipped"})

FOUNDER_HANDS_ON_RE = re.compile(
    r"cannot be fully automated|alix writes|finished-by-alix|"
    r"needs alix'?s hands|first-person founder",
    re.I,
)

STOPWORDS = frozenset({
    "the", "a", "an", "for", "and", "or", "vs", "to", "of", "in", "your",
    "you", "is", "it", "on", "with", "from", "this", "that", "how",
})

# Notes stamp: "content engine (supply_list_buried). picked=2026-08-23"
ENGINE_NOTE_RE = re.compile(
    r"content engine \(([a-z0-9_]+)\)(?:.*?picked=(\d{4}-\d{2}-\d{2}))?",
    re.I,
)

EVENT_THIS_WEEKS_PICK = "this_weeks_pick"
EVENT_SCHEDULE_NUDGE = "schedule_nudge"
MIDWEEK_NUDGE_DAYS = 3

# Alix's drag board (same idea as Cursor Tasks). Her Column is the decision.
COL_IDEAS = "Ideas"
COL_DRAFT = "Draft this"
COL_REVIEW = "Needs my look"
COL_PUBLISH = "Publish this"
COL_SCHEDULE = "Publish on schedule"
COL_LIVE = "Live"
COL_PARKED = "Parked"
BOARD_SKIP_TITLES = frozenset({
    "how this board works",
    "drop a card here",
})
# A short list she can drag, not 18 of the same joke. Quiet logistics
# still stay off Ideas; this only caps how many screenshot-worthy
# cards sit there at once. Park one and a new one can fill the slot.
MAX_OPEN_IDEA_CARDS = 4
PUBLISHABLE_STATUSES = frozenset({"Ready for Review", "Approved"})
BLOG_BOARD_URL = (
    "https://www.notion.so/524287e64eca44aea3e08dbc0ac2b3fd"
    "?v=3c34f2f99ec5818abd76000c81a359f7"
)
THIS_WEEK_DAYS = 6
COOLDOWN_DAYS = 20
FRESH_SIGNAL_DAYS = 14
TARGET_WORD_COUNT = "900-1200"

IG_HOUSE_RULES = (
    "Cream tile #FDF8F3. Fraunces: coral upright first phrase, blue italic "
    "emphasis. Wordmark footer. No pricing. No invented testimonials or "
    "stats. Story-led short caption. Not a Reel."
)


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
# Seasonal growth calendar — screenshot-able, searchable, Instagram-native
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Moment:
    id: str
    title: str
    start: Tuple[int, int]
    end: Tuple[int, int]
    peak: Tuple[int, int]
    keywords: Tuple[str, ...]
    seo: Tuple[str, ...]
    layer: str
    priority: str
    ig_share: int  # 1-10, how postable is the carousel
    growth_why: str
    guidance: str
    ig_format: str  # carousel | tile
    ig_eyebrow: str
    ig_hook: str  # coral upright + *blue italic*
    ig_slides: Tuple[str, ...]
    ig_caption: str


def _g(role: str, include: str, avoid: str) -> str:
    return (
        f"## Strategic role\n{role}\n\n"
        f"## What to include\n{include}\n\n"
        f"## What to avoid\n{avoid}\n\n"
        f"## Drafter note\n"
        "Write the blog post only. Do not rewrite the Instagram section "
        "— it is already final for the grid.\n"
    )


# If a sister would not screenshot it and send it in the group text,
# it does not belong on this list. Logistics-only "the date was in an
# email" is not a post. A line she already says out loud is.
SEASONAL_MOMENTS: Tuple[Moment, ...] = (
    Moment(
        id="supply_list_buried",
        title="The supply list was email 23",
        start=(8, 12), end=(9, 8), peak=(8, 28),
        keywords=("supply list", "school supplies list", "crayon list",
                  "what to buy for school"),
        seo=("school supply list in email",
             "where is the school supply list"),
        layer="Symptom", priority="High", ig_share=7,
        growth_why=(
            "First week of school, she is hunting one PDF. Useful in a quiet "
            "week. Not a group-text screenshot, so it stays off Ideas."
        ),
        guidance=_g(
            "The supply list is never the email. It is buried in a newsletter, "
            "a portal, or a forwarded thread. Rank for the hunt.",
            "A real Monday scene: 23 emails, the list is in one of them, "
            "Target closes at 9. Two kids, two lists. Gmail search fails "
            "because the subject was 'Welcome to 3rd grade'.",
            "No affiliate links. No 'best backpacks'. DailyNest last. "
            "No shaming.",
        ),
        ig_format="carousel",
        ig_eyebrow="FIRST WEEK",
        ig_hook="The supply list was *email 23.*",
        ig_slides=(
            "The supply list was *email 23.*",
            "Subject line: Welcome to 3rd grade. The PDF was page 4.",
            "Two kids. Two lists. Target closes at 9.",
            "One briefing. The list is on it. *Before you drive.*",
        ),
        ig_caption=(
            "It is never the email titled Supply List. It is inside a "
            "welcome newsletter, or a portal, or the thread your co-parent "
            "forwarded at 6am. DailyNest reads the pile and puts the actual "
            "list in the morning briefing, by kid. You shop once."
        ),
    ),
    Moment(
        id="form_pile",
        title="Six forms. Four teachers. One due tomorrow.",
        start=(8, 15), end=(9, 20), peak=(9, 4),
        keywords=("emergency card", "media release", "school forms due",
                  "permission packet"),
        seo=("school forms due first week",
             "emergency contact card school email"),
        layer="Symptom", priority="High", ig_share=10,
        growth_why=(
            "This is the screenshot. September forms arrive from four "
            "teachers and one is always due tomorrow. We do not have this "
            "post live."
        ),
        guidance=_g(
            "The first two weeks of school are a form pile, not a newsletter "
            "pile. Name the forms. Pull the due dates. That is the product.",
            "Emergency card, media release, volunteer signup, field trip "
            "slip. Four teachers, one due tomorrow. Two kids doubles it. "
            "A calendar she had to type herself is not the fix.",
            "No productivity-guru tone. Do not invent a school district. "
            "DailyNest is the last paragraph.",
        ),
        ig_format="carousel",
        ig_eyebrow="SEPTEMBER",
        ig_hook="Six forms. Four teachers. *One due tomorrow.*",
        ig_slides=(
            "Six forms. Four teachers. *One due tomorrow.*",
            "Emergency card. Media release. Volunteer signup. Field trip.",
            "They do not arrive in one email. They arrive all week.",
            "One list. Sorted by kid. *What's first.*",
        ),
        ig_caption=(
            "The emergency card. The media release. The volunteer signup. "
            "The field trip slip. In September they arrive from four "
            "different teachers across a week, and one of them is always "
            "due tomorrow. DailyNest pulls every due date out of the pile "
            "and puts it on one list."
        ),
    ),
    Moment(
        id="two_inboxes",
        title="Your school added an app. Now you have two inboxes.",
        start=(8, 12), end=(9, 30), peak=(9, 8),
        keywords=("parentsquare", "classdojo notifications", "seesaw app",
                  "school app plus email"),
        seo=("ParentSquare too many notifications",
             "ClassDojo too many notifications",
             "school app and email"),
        layer="Symptom", priority="High", ig_share=8,
        growth_why=(
            "August force-enrollment. Parents google how to make the new "
            "school app stop. Useful settings post, then the honest line: "
            "email did not go away."
        ),
        guidance=_g(
            "Every August a wave of parents is force-enrolled in ParentSquare "
            "or ClassDojo and googles how to mute it. Rank for that. Then "
            "say the quiet part: the emails kept coming.",
            "What actually changed. What she can mute. What still lands in "
            "Gmail. Name ParentSquare and ClassDojo. One settings walkthrough, "
            "marked [verify] if a menu path is not certain.",
            "Do not pretend DailyNest replaces the school app. Do not invent "
            "menu paths.",
        ),
        ig_format="carousel",
        ig_eyebrow="THE NEW APP",
        ig_hook="Your school added an app. *Your inbox got louder.*",
        ig_slides=(
            "Your school added an app. *Your inbox got louder.*",
            "Mute the cheer. Keep the early dismissal.",
            "The emails did not stop. They just had company.",
            "One briefing that reads both. *You still have one coffee.*",
        ),
        ig_caption=(
            "ParentSquare, ClassDojo, Seesaw. The school meant well. Then "
            "you had the app AND the email AND the portal. DailyNest does "
            "not replace the school app. It reads the email the app still "
            "sends, and the ones it never did, and gives you one briefing."
        ),
    ),
    Moment(
        id="whos_got_pickup",
        title="I thought you had pickup",
        start=(8, 15), end=(9, 25), peak=(9, 3),
        keywords=("i thought you had it", "who has pickup",
                  "co-parent school email", "share the briefing"),
        seo=("co-parent missed school email",
             "how to share school emails with spouse"),
        layer="Symptom", priority="High", ig_share=9,
        growth_why=(
            "Two-parent households feel the crossed wires hardest the first "
            "month of school. The grid already knows this line. The blog "
            "does not."
        ),
        guidance=_g(
            "The product story is the handoff, not the inbox. Two people, "
            "two Gmails, one kid who needs to be picked up at 11:30.",
            "The text that says 'I thought you had it.' One parent got the "
            "email. The other got a different one. Sharing a login is not "
            "how families run. Keep it to the briefing both of them read.",
            "No relationship advice. No 'just communicate better'. Do not "
            "invent a household price.",
        ),
        ig_format="carousel",
        ig_eyebrow="SHARE THE LOAD",
        ig_hook="\"I thought you had it.\" *Not this school year.*",
        ig_slides=(
            "\"I thought you had it.\" *Not this school year.*",
            "You sign up. They just get the briefing.",
            "Nobody has to remember a login.",
            "Tap once to say who's got it. Pickup, the form, the party.",
        ),
        ig_caption=(
            "\"I thought you had it\" is how a permission slip goes unsigned. "
            "DailyNest can send the same daily briefing to both of you, then "
            "let you tap once to say who's covering pickup, the form, the "
            "party. September is when two-parent households feel the crossed "
            "wires hardest."
        ),
    ),
    Moment(
        id="unpaid_admin",
        title="I did not apply to be the school's unpaid admin",
        start=(8, 12), end=(10, 15), peak=(8, 22),
        keywords=("school unpaid admin", "parent volunteer default",
                  "mental load school emails"),
        seo=("mental load school emails",
             "why am I the school administrator"),
        layer="Symptom", priority="High", ig_share=10,
        growth_why=(
            "This is the line she sends her sister. Not a checklist. "
            "The job she never posted for."
        ),
        guidance=_g(
            "Name the job: unofficial office manager for a building that "
            "already has a staff. Forms, spirit week, the portal password, "
            "the volunteer slot that filled while she was in a meeting.",
            "One scene where she is doing school ops at 9:40pm. Two kids "
            "doubles the department. The product is not 'be more organized.' "
            "It is stop holding the whole office in your head.",
            "No 'mama' voice. No girlboss. No productivity tips. DailyNest "
            "last, and only as the briefing that does the sorting.",
        ),
        ig_format="carousel",
        ig_eyebrow="THE JOB",
        ig_hook="I did not apply *to be the school's unpaid admin.*",
        ig_slides=(
            "I did not apply *to be the school's unpaid admin.*",
            "Forms. Spirit week. A portal password I reset twice.",
            "The volunteer slot filled while I was in a meeting.",
            "I can do the job. *I should not have to invent it every morning.*",
        ),
        ig_caption=(
            "Nobody posted this job. You still have it. DailyNest reads "
            "the pile and puts the actual work on one morning list so "
            "the school office in your head can close."
        ),
    ),
    Moment(
        id="default_parent",
        title="I'm the default parent. I never applied.",
        start=(8, 12), end=(10, 31), peak=(8, 25),
        keywords=("default parent", "default parent school emails",
                  "why am i the only one who sees school email"),
        seo=("default parent school emails",
             "one parent gets all the school emails"),
        layer="Symptom", priority="High", ig_share=10,
        growth_why=(
            "Identity post. She already uses this phrase. The grid will "
            "save it. The blog has never said it."
        ),
        guidance=_g(
            "The default parent is the one the school emails, the nurse "
            "calls, the coach texts. Not a personality. A setting nobody "
            "chose.",
            "One inbox has everything. The other has a forwarded FYI at "
            "11pm. Sharing a Gmail password is not how families run. The "
            "briefing can go to both.",
            "No relationship advice. No 'just tell him to check email.' "
            "Do not invent a household price.",
        ),
        ig_format="carousel",
        ig_eyebrow="DEFAULT PARENT",
        ig_hook="I'm the default parent. *I never applied.*",
        ig_slides=(
            "I'm the default parent. *I never applied.*",
            "The school has one email on file. Guess whose.",
            "He got the FYI at 11pm. I got the due date at 9am.",
            "Same briefing. Both of you. *Nobody copies anyone.*",
        ),
        ig_caption=(
            "Default parent is not a personality. It is the email the "
            "school has on file. DailyNest sends the same morning briefing "
            "to both of you. You still do the job. You do not have to be "
            "the forwarding machine."
        ),
    ),
    Moment(
        id="other_mom",
        title="I found out from another mom. Again.",
        start=(8, 12), end=(11, 15), peak=(9, 8),
        keywords=("found out from another mom", "school mom told me",
                  "missed school email another parent"),
        seo=("found out from another parent school",
             "how do other parents know school news"),
        layer="Symptom", priority="High", ig_share=10,
        growth_why=(
            "The shame is social, not logistical. This is the screenshot "
            "in the group chat."
        ),
        guidance=_g(
            "The information existed. It lived in a newsletter, a portal, "
            "or a thread she did not open. Another parent texted. That is "
            "the product failure the school will never admit.",
            "Pickup line. The bake sale tomorrow. The early dismissal "
            "already in progress. Stay kind. She is not flaky. The channel "
            "is broken.",
            "No shaming other moms. No 'just join the Facebook group.' "
            "DailyNest last.",
        ),
        ig_format="carousel",
        ig_eyebrow="THE PICKUP LINE",
        ig_hook="I found out from another mom. *Again.*",
        ig_slides=(
            "I found out from another mom. *Again.*",
            "Bake sale tomorrow. Early dismissal today. She saw the email.",
            "I had it too. In a newsletter. Under 'a few reminders.'",
            "I want the briefing. *Not the grapevine.*",
        ),
        ig_caption=(
            "The grapevine is not a school system. DailyNest reads the "
            "same pile that other mom read, and puts the actual thing on "
            "your morning list so pickup is not how you find out."
        ),
    ),
    Moment(
        id="seven_year_old_ceo",
        title="A 7-year-old has more meetings than you do",
        start=(8, 12), end=(11, 30), peak=(9, 5),
        keywords=("kid schedule busier than mine", "child calendar overload",
                  "too many kids activities emails"),
        seo=("kids have too many activities",
             "child schedule busier than parents"),
        layer="Symptom", priority="High", ig_share=10,
        growth_why=(
            "The line from our own social voice. Absurd on purpose. "
            "She will send it."
        ),
        guidance=_g(
            "Soccer, Hebrew school, a birthday, picture day, a form. "
            "All Tuesday. The joke is the calendar. The wound is that "
            "none of it arrived in one place.",
            "Count the conflicts like a real week. Two kids. One 6pm. "
            "The emails that created the week landed across four days.",
            "No 'cut activities' lecture. No slow-parenting essay. "
            "DailyNest is how she sees the week, not how she empties it.",
        ),
        ig_format="carousel",
        ig_eyebrow="THE CALENDAR",
        ig_hook="A 7-year-old has *more meetings than you do.*",
        ig_slides=(
            "A 7-year-old has *more meetings than you do.*",
            "Soccer. Hebrew school. A birthday. Picture day. A form.",
            "All Tuesday. The emails arrived all week.",
            "One briefing. *Then you can actually pick.*",
        ),
        ig_caption=(
            "Your kid has a denser calendar than your job. The invites "
            "did not arrive together. DailyNest puts the week on one "
            "morning list so you can see the collision before Tuesday "
            "does."
        ),
    ),
    Moment(
        id="group_chat",
        title="The class group chat is not a school system",
        start=(8, 15), end=(11, 30), peak=(9, 10),
        keywords=("class group chat", "class mom text thread",
                  "school information in imessage"),
        seo=("class group chat too many messages",
             "school updates in group text"),
        layer="Symptom", priority="High", ig_share=9,
        growth_why=(
            "This is where she actually lives. The chat is loud, late, "
            "and missing the PDF."
        ),
        guidance=_g(
            "The group chat is love and also a firehose. Someone dumps "
            "a screenshot. Someone asks a question the newsletter already "
            "answered. The actual form is not in the chat.",
            "Mute vs miss. The one text that was the early dismissal. "
            "DailyNest is not another chat. It is the briefing so she "
            "can mute the chat and still know.",
            "Do not dunk on class moms. Do not pitch 'leave the chat.'",
        ),
        ig_format="carousel",
        ig_eyebrow="THE CHAT",
        ig_hook="The class group chat *is not a school system.*",
        ig_slides=(
            "The class group chat *is not a school system.*",
            "47 texts. One screenshot of a PDF. Nobody attached the PDF.",
            "Mute it and you miss the early dismissal. Stay and you miss your evening.",
            "Read the briefing. *Then mute whoever you want.*",
        ),
        ig_caption=(
            "The chat is where parents are. It is not where the school "
            "put the form. DailyNest reads the email the chat is guessing "
            "about, and puts the actual thing on the morning list."
        ),
    ),
    Moment(
        id="nanny_inbox",
        title="The sitter has the kids. The email has the early dismissal.",
        start=(8, 12), end=(9, 30), peak=(8, 27),
        keywords=("nanny school email", "sitter early dismissal",
                  "share school updates with caregiver"),
        seo=("share school emails with nanny",
             "caregiver school pickup changes"),
        layer="Symptom", priority="High", ig_share=9,
        growth_why=(
            "Working-parent specific. The person with the kids is not "
            "on the school email. September makes this expensive."
        ),
        guidance=_g(
            "Early dismissal, a late bus, a nurse note. The sitter is "
            "at the school. The email is on the parent's phone at work.",
            "Forwarding at 11:40am is not a system. The briefing can "
            "include a second recipient. Stay practical.",
            "Do not write a nanny-management guide. Do not invent "
            "legal advice about who can pick up.",
        ),
        ig_format="carousel",
        ig_eyebrow="WHO'S WITH THEM",
        ig_hook="The sitter has the kids. *The email has the early dismissal.*",
        ig_slides=(
            "The sitter has the kids. *The email has the early dismissal.*",
            "You saw it at 1:15. Pickup was 12:40.",
            "Forwarding at lunch is not a system.",
            "Same briefing. Sitter on the list. *Before anyone leaves.*",
        ),
        ig_caption=(
            "The person standing at school is not on the school's email. "
            "DailyNest can send the same morning briefing to you and to "
            "whoever is actually there at 12:40."
        ),
    ),
    Moment(
        id="fall_sports",
        title="The coach texts. School emails. The league has a portal.",
        start=(8, 20), end=(9, 30), peak=(9, 8),
        keywords=("fall sports signup", "soccer registration email",
                  "rec league deadline", "teamsnap"),
        seo=("kids sports signup deadline",
             "soccer registration email kids"),
        layer="Symptom", priority="High", ig_share=9,
        growth_why=(
            "Three channels, one Saturday. She already jokes about this. "
            "Write the joke, then the collision."
        ),
        guidance=_g(
            "Coach text. School email. League portal. None of them know "
            "the others exist. The collision is a Saturday with two "
            "practices and a form.",
            "One kid, two sports. A deadline that lived in TeamSnap. A "
            "picture day the school emailed the same week.",
            "Do not rank leagues. Do not pretend we book them.",
        ),
        ig_format="carousel",
        ig_eyebrow="THREE INBOXES",
        ig_hook="The coach texts. School emails. *The league has a portal.*",
        ig_slides=(
            "The coach texts. School emails. *The league has a portal.*",
            "None of them know the others exist.",
            "Two practices. One Saturday. A form due Friday.",
            "One list. *Before you promise both coaches.*",
        ),
        ig_caption=(
            "Fall sports does not live in one place. DailyNest reads the "
            "email. You still read the coach. At least the Saturday "
            "collision shows up on the morning list before you say yes "
            "to both."
        ),
    ),
    Moment(
        id="picture_day",
        title="Wrong kid. Wrong shirt. Picture day.",
        start=(9, 1), end=(10, 20), peak=(9, 18),
        keywords=("picture day", "school photos", "photo day outfit",
                  "wrong shirt picture day"),
        seo=("school picture day reminder",
             "forgot picture day"),
        layer="Symptom", priority="Medium", ig_share=9,
        growth_why=(
            "The 7:40am feeling. Tiny, dated, and she will send the slide."
        ),
        guidance=_g(
            "Lead with the wrong shirt, not the newsletter. Then the sibling "
            "whose day is Thursday. Then where the date actually lived.",
            "One kid Tuesday. The other Thursday. Different collared shirts. "
            "The subject line was September newsletter.",
            "No shaming. No outfit roundup with affiliate links. DailyNest "
            "once, late.",
        ),
        ig_format="carousel",
        ig_eyebrow="PICTURE DAY",
        ig_hook="Wrong kid. Wrong shirt. *Picture day.*",
        ig_slides=(
            "Wrong kid. Wrong shirt. *Picture day.*",
            "One kid Tuesday. The other Thursday. Different collars.",
            "The email subject was 'September newsletter'.",
            "It is on the briefing *the morning it matters.*",
        ),
        ig_caption=(
            "Picture day is never the emergency. Until it is 7:40am and the "
            "wrong kid is in the wrong shirt. The date lived in a newsletter "
            "from two weeks ago. DailyNest flags it the morning of, by kid."
        ),
    ),
    Moment(
        id="open_house",
        title="I walked into curriculum night with nothing",
        start=(8, 25), end=(9, 30), peak=(9, 12),
        keywords=("back to school night", "curriculum night",
                  "open house school", "what to ask teacher"),
        seo=("back to school night what to ask",
             "curriculum night school email"),
        layer="Symptom", priority="Medium", ig_share=8,
        growth_why=(
            "The feeling is walking in cold. The packet was email 11. "
            "Useful questions, then the honest why she didn't have them."
        ),
        guidance=_g(
            "Lead with the parking-lot phone-hunt. Then three questions "
            "worth asking. Then the inbox reason she walked in empty-handed.",
            "Two buildings, one night, two start times. The PDF that said "
            "please read before you come.",
            "Do not write 17 expert questions. No first-person founder essay.",
        ),
        ig_format="carousel",
        ig_eyebrow="CURRICULUM NIGHT",
        ig_hook="I walked into curriculum night *with nothing.*",
        ig_slides=(
            "I walked into curriculum night *with nothing.*",
            "The packet said please read this first. It was email 11.",
            "Two buildings. One night. Two different start times.",
            "Read it with coffee. *Not in the hallway at 6pm.*",
        ),
        ig_caption=(
            "The time, the room, the 'please read before you come' packet. "
            "DailyNest puts them on the morning briefing so you walk in "
            "knowing what to ask, not hunting your inbox in the parking lot."
        ),
    ),
    Moment(
        id="nurse_email",
        title="The nurse emailed at 11:42. I saw it at pickup.",
        start=(9, 1), end=(6, 15), peak=(9, 22),
        keywords=("school nurse email", "nurse called pickup",
                  "child sick at school email"),
        seo=("school nurse email missed",
             "kid sick at school didn't see email"),
        layer="Symptom", priority="High", ig_share=9,
        growth_why=(
            "The body-feeling post. Not a balance notice. A kid waiting "
            "in the office while the email sat unopened."
        ),
        guidance=_g(
            "One morning. The nurse note. Work. The kid who waited. Stay "
            "kind. The channel is email for something that should have "
            "been a text, and DailyNest still would have put it on the "
            "list if it arrived before the briefing. Be honest about that.",
            "If it arrived at 11:42, the morning briefing already sent. "
            "Say the product does not replace a phone call. Say the "
            "pattern around it: fever policy PDFs, pickup lists, the "
            "sibling who also needs a plan.",
            "No medical advice. No scare. DailyNest is not the nurse line.",
        ),
        ig_format="tile",
        ig_eyebrow="THE OFFICE",
        ig_hook="The nurse emailed at 11:42. *I saw it at pickup.*",
        ig_slides=(
            "The nurse emailed at 11:42. *I saw it at pickup.*",
        ),
        ig_caption=(
            "Some things should be a call. The fever policy, the pickup "
            "list, the 'keep them home if' PDF should not be a scavenger "
            "hunt the night before. DailyNest puts those on the briefing. "
            "The 11:42 email still wants a phone."
        ),
    ),
    Moment(
        id="volunteer_trap",
        title="One PTA email is a snow day. The other is your Saturday.",
        start=(8, 25), end=(11, 15), peak=(9, 18),
        keywords=("pta volunteer email", "school volunteer signup",
                  "class parent ask"),
        seo=("pta volunteer emails",
             "school volunteer signup too many"),
        layer="Symptom", priority="Medium", ig_share=9,
        growth_why=(
            "She can smell the volunteer trap. Help her keep the real "
            "logistics and skip the guilt."
        ),
        guidance=_g(
            "Two emails that look the same. One is early dismissal. One "
            "is three hours of a Saturday. DailyNest should surface the "
            "first and not turn the second into a fake personal to-do.",
            "The subject lines that both say 'a quick ask.' Stay funny. "
            "Do not dunk on PTA. They are tired too.",
            "No 'just say no' essay. No guilt. DailyNest last.",
        ),
        ig_format="carousel",
        ig_eyebrow="QUICK ASK",
        ig_hook="One PTA email is a snow day. *The other is your Saturday.*",
        ig_slides=(
            "One PTA email is a snow day. *The other is your Saturday.*",
            "Same sender. Same 'quick ask.' Completely different job.",
            "I can miss the bake sale. I cannot miss 11:30 pickup.",
            "The briefing should know *which is which.*",
        ),
        ig_caption=(
            "Schools send logistics and volunteer asks in the same voice. "
            "DailyNest is for the snow day, the form, the early dismissal. "
            "The Saturday shift can stay in the newsletter."
        ),
    ),
    Moment(
        id="spirit_week",
        title="Spirit week is seven emails and a glue gun",
        start=(9, 8), end=(10, 25), peak=(10, 2),
        keywords=("spirit week", "twin day school",
                  "crazy hair day email", "pajama day school"),
        seo=("school spirit week emails",
             "crazy hair day reminder"),
        layer="Symptom", priority="Medium", ig_share=9,
        growth_why=(
            "October screenshot. Twin day, pajama day, the color that "
            "changed. Two kids, two themes."
        ),
        guidance=_g(
            "The week is a costume shop in email form. Stay specific: "
            "Tuesday is twins. Thursday is the color that is not what "
            "last year's PDF said.",
            "Sibling schools that do not match. The glue gun at 7:40. "
            "Funny, not mean.",
            "No craft roundup. No Amazon list.",
        ),
        ig_format="carousel",
        ig_eyebrow="SPIRIT WEEK",
        ig_hook="Spirit week is seven emails *and a glue gun.*",
        ig_slides=(
            "Spirit week is seven emails *and a glue gun.*",
            "Tuesday is twins. Thursday is a color that changed.",
            "Two kids. Two schools. Two different Tuesdays.",
            "The actual theme. *The morning it matters.*",
        ),
        ig_caption=(
            "Spirit week is not one email. It is a new instruction every "
            "night. DailyNest puts tomorrow's theme on the morning list "
            "so you are not in the hallway with the wrong color."
        ),
    ),
    Moment(
        id="halloween",
        title="The Halloween email thread is already longer than the costume",
        start=(10, 1), end=(10, 31), peak=(10, 22),
        keywords=("halloween parade school", "costume theme classroom",
                  "trunk or treat email"),
        seo=("school halloween emails",
             "halloween parade school reminder"),
        layer="Symptom", priority="Medium", ig_share=8,
        growth_why=(
            "October is a cluster of dated, kid-specific emails. Parade "
            "theme, allergy-safe treats, a form for the class party."
        ),
        guidance=_g(
            "Timely search plus a shareable scene. One classroom, one "
            "after-school, two different costume rules.",
            "Theme day, parade time, the no-nut notice, the sibling whose "
            "school does not celebrate. Keep it short.",
            "No costume roundup. No candy rankings.",
        ),
        ig_format="carousel",
        ig_eyebrow="OCTOBER",
        ig_hook="Orange shirt in one class. *No costume in the other.*",
        ig_slides=(
            "Orange shirt in one class. *No costume in the other.*",
            "The parade is 1:15. Pickup is 1:00. The email said both.",
            "Allergy-safe treats. A form. A theme you missed.",
            "Both kids. Both rules. *On one briefing.*",
        ),
        ig_caption=(
            "One classroom wants a theme. After-school wants something "
            "else. The parade time and the pickup time do not agree. "
            "DailyNest puts the actual instructions on the morning list "
            "so you are not negotiating a costume in the kitchen at 7:50."
        ),
    ),
    Moment(
        id="conferences",
        title="I booked the wrong kid's conference",
        start=(10, 1), end=(11, 20), peak=(10, 28),
        keywords=("parent teacher conference signup", "ptc slots",
                  "signupgenius conference", "wrong kid conference"),
        seo=("parent teacher conference reminder",
             "conference signup school email"),
        layer="Symptom", priority="Medium", ig_share=7,
        growth_why=(
            "The joke she already tells. Two buildings, one overlapping "
            "slot. Quiet on Ideas; Sunday can still grab it."
        ),
        guidance=_g(
            "Lead with the mix-up, not SignUpGenius. Then the three links. "
            "Then the night-before briefing.",
            "Two kids, two buildings, one overlapping slot. The reminder "
            "that looked like a newsletter.",
            "Do not write a 'how to prepare for conferences' parenting guide.",
        ),
        ig_format="carousel",
        ig_eyebrow="CONFERENCES",
        ig_hook="I booked the *wrong kid's conference.*",
        ig_slides=(
            "I booked the *wrong kid's conference.*",
            "Two kids. Two buildings. One overlapping slot.",
            "SignUpGenius. The portal. A teacher who emailed a different link.",
            "Both times, on the briefing. *The night before.*",
        ),
        ig_caption=(
            "Conference signup is never in one place. DailyNest pulls the "
            "links and the times out of whichever email they arrived in, "
            "and puts both kids on the morning list so you are not double-"
            "booked in two buildings."
        ),
    ),
    Moment(
        id="thanksgiving_week",
        title="Wednesday is 11:30 and nobody is watching your kid",
        start=(11, 10), end=(11, 30), peak=(11, 20),
        keywords=("thanksgiving early dismissal", "half day thanksgiving",
                  "no aftercare wednesday"),
        seo=("thanksgiving school schedule",
             "early dismissal thanksgiving week"),
        layer="Symptom", priority="Low", ig_share=6,
        growth_why=(
            "The leftover that is actually childcare. Working parents "
            "search this. It is not a screenshot, so it stays off Ideas."
        ),
        guidance=_g(
            "Lead with the coverage hole, not the newsletter. Wednesday "
            "early pickup, no after-school, the bus that does not run.",
            "One working-parent scene. 11:30 lived in paragraph three.",
            "No recipe content. No gratitude-list filler.",
        ),
        ig_format="tile",
        ig_eyebrow="SHORT WEEK",
        ig_hook="Wednesday is 11:30. *It was paragraph three.*",
        ig_slides=(
            "Wednesday is 11:30. *It was paragraph three.*",
        ),
        ig_caption=(
            "Thanksgiving week is not a holiday in the school newsletter. "
            "It is an early dismissal, a dead aftercare, a bus that does "
            "not run. DailyNest puts the actual pickup time on Wednesday "
            "morning's briefing. Not buried in last week's PDF."
        ),
    ),
    Moment(
        id="winter_break",
        title="Winter break is a childcare problem wearing a newsletter",
        start=(11, 20), end=(12, 20), peak=(12, 5),
        keywords=("winter break childcare", "holiday break camp",
                  "school closed december"),
        seo=("winter break childcare",
             "school winter break schedule"),
        layer="Symptom", priority="High", ig_share=7,
        growth_why=(
            "Working parents search this in November. Useful. Not a "
            "group-text screenshot, so it stays off Ideas."
        ),
        guidance=_g(
            "When school is closed, what after-school does, the camp that "
            "still needs a form. Keep it practical.",
            "The newsletter from November 12. Two different districts, two "
            "different last days. A camp deposit.",
            "Do not invent district calendars. Speak to the email, not the "
            "district site.",
        ),
        ig_format="carousel",
        ig_eyebrow="WINTER BREAK",
        ig_hook="School is closed Dec 22. *The email was Nov 12.*",
        ig_slides=(
            "School is closed Dec 22. *The email was Nov 12.*",
            "Aftercare is also closed. That was a different PDF.",
            "The camp still wants a form. And a deposit.",
            "The dates, on the briefing. *While you can still plan.*",
        ),
        ig_caption=(
            "Winter break is a childcare problem disguised as a newsletter. "
            "DailyNest pulls the closed dates out of whichever PDF they "
            "arrived in, so you are not finding out on December 21 that "
            "aftercare is closed too."
        ),
    ),
    Moment(
        id="camp_research",
        title="It's January and I'm already behind on camp",
        start=(1, 15), end=(3, 1), peak=(2, 1),
        keywords=("camp fair january", "summer camp research",
                  "camp brochure email", "behind on camp"),
        seo=("when to start looking at summer camps",
             "summer camp research"),
        layer="Symptom", priority="Medium", ig_share=6,
        growth_why="Camp is a DailyNest-native season. January is calm. March is not.",
        guidance=_g(
            "The feeling is already-behind, not a brochure recap. Sibling "
            "sessions that do not overlap. The waitlist that opened Tuesday.",
            "The fair flyer. The returning-camper deadline in a January note.",
            "Do not rank camps. Do not pretend we book them.",
        ),
        ig_format="tile",
        ig_eyebrow="CAMP SEASON",
        ig_hook="It's January. *I'm already behind on camp.*",
        ig_slides=(
            "It's January. *I'm already behind on camp.*",
        ),
        ig_caption=(
            "The brochure is in your inbox in January. The returning-camper "
            "deadline is in a different one. DailyNest puts camp dates on "
            "the briefing while they are still research, not a scramble."
        ),
    ),
    Moment(
        id="camp_registration",
        title="I thought I signed up for camp",
        start=(2, 15), end=(4, 15), peak=(3, 10),
        keywords=("camp registration deadline", "summer camp signup email",
                  "forgot camp deposit", "thought i signed up for camp"),
        seo=("summer camp registration deadline",
             "forgot camp signup"),
        layer="Symptom", priority="Critical", ig_share=9,
        growth_why=(
            "Highest-intent seasonal search of the year, and the line she "
            "says out loud. A missed camp deadline is a childcare crisis."
        ),
        guidance=_g(
            "Lead with 'I thought I signed up.' Then two kids, two camps, "
            "one deposit. Then the February email that actually held the date.",
            "Returning-camper window. Sibling discount. The waitlist.",
            "No camp-ranking list. DailyNest last. No fake urgency.",
        ),
        ig_format="carousel",
        ig_eyebrow="CAMP DEADLINE",
        ig_hook="I thought I *signed up for camp.*",
        ig_slides=(
            "I thought I *signed up for camp.*",
            "Two kids. Two camps. One deposit.",
            "Returning-camper window. You are not returning if you miss it.",
            "The date, on the briefing. *While there are still spots.*",
        ),
        ig_caption=(
            "Camp signup is a childcare deadline wearing a newsletter. "
            "DailyNest pulls the date out of whichever February email it "
            "lived in, and puts it on the morning list before the session "
            "fills."
        ),
    ),
    Moment(
        id="spring_break",
        title="School is off. Aftercare didn't get the memo.",
        start=(3, 1), end=(4, 15), peak=(3, 20),
        keywords=("spring break childcare", "april break camp",
                  "school closed spring"),
        seo=("spring break childcare",
             "school spring break schedule"),
        layer="Symptom", priority="Medium", ig_share=6,
        growth_why="Same job as winter break, different month.",
        guidance=_g(
            "Closed days, the camp that still wants a form, the early "
            "dismissal on the Friday before.",
            "Two schools, two different weeks. A coverage gap on a Thursday.",
            "Do not write a travel guide.",
        ),
        ig_format="tile",
        ig_eyebrow="SPRING BREAK",
        ig_hook="School is off. *Aftercare didn't get the memo.*",
        ig_slides=(
            "School is off. *Aftercare didn't get the memo.*",
        ),
        ig_caption=(
            "Spring break dates arrived in a PDF in February. The camp "
            "form arrived in a different email. DailyNest puts both on "
            "the briefing while you can still make a plan."
        ),
    ),
    Moment(
        id="end_of_year",
        title="Wear blue. Not yellow. Field day is Wednesday.",
        start=(5, 1), end=(6, 15), peak=(5, 20),
        keywords=("field day shirt color", "yearbook order email",
                  "moving up ceremony", "last day of school email"),
        seo=("end of school year emails",
             "field day school reminder"),
        layer="Symptom", priority="Medium", ig_share=8,
        growth_why="May is a pile of one-off dated items. The screenshot is the shirt.",
        guidance=_g(
            "Lead with the wrong color. Then yearbook, moving-up, the last "
            "day that is 11:30. Two kids, two schools.",
            "The teacher gift thread can be a beat, not the post. Stay funny.",
            "No 'savor the moment' closer.",
        ),
        ig_format="carousel",
        ig_eyebrow="MAY",
        ig_hook="Wear blue. Not yellow. *Field day is Wednesday.*",
        ig_slides=(
            "Wear blue. Not yellow. *Field day is Wednesday.*",
            "Yearbook form. Moving-up ceremony. Only one grade.",
            "Last day is 11:30. Aftercare is not.",
            "Eight emails. One briefing. *Before you pack the bag.*",
        ),
        ig_caption=(
            "May is not one last newsletter. It is field day, the yearbook "
            "form, a moving-up ceremony for one kid, and an early dismissal "
            "on the last day. DailyNest puts the dated ones on the morning "
            "list so you are not the parent in the wrong color shirt."
        ),
    ),
    Moment(
        id="camp_started",
        title="Camp is Monday. The packing list is from May.",
        start=(5, 20), end=(7, 15), peak=(6, 15),
        keywords=("camp packing list email", "camp bus stop change",
                  "first day of camp labeled clothes"),
        seo=("summer camp packing list email",
             "camp bus schedule"),
        layer="Symptom", priority="Medium", ig_share=6,
        growth_why="Once camp starts the emails do not stop — buses, labeled clothes, early Fridays.",
        guidance=_g(
            "The PDF packing list, the bus that changed stops, the no-nut "
            "notice. Keep it to the inbox.",
            "First-day drop-off time that moved. A sibling on a different "
            "bus.",
            "Do not recap last summer. No packing-list affiliate links.",
        ),
        ig_format="carousel",
        ig_eyebrow="CAMP WEEK ONE",
        ig_hook="The packing list was in May. *Camp starts Monday.*",
        ig_slides=(
            "The packing list was in May. *Camp starts Monday.*",
            "Labeled clothes. No nuts. A bus stop that moved.",
            "Two kids. Two camps. Two different drop-off times.",
            "The list, on Sunday's briefing. *Not in a May PDF.*",
        ),
        ig_caption=(
            "Camp emails do not stop when you sign up. The packing list, "
            "the bus change, the no-nut notice. DailyNest puts Monday's "
            "drop-off on Sunday's briefing so you are not packing from "
            "memory."
        ),
    ),
    # Quiet-week fallback. Peak sits in midsummer so it loses to in-season plays.
    Moment(
        id="forwarded_thread",
        title="She forwarded you 12 school emails. That is not a system.",
        start=(1, 1), end=(12, 31), peak=(7, 10),
        keywords=("forwarded school emails", "spouse forwarded newsletter",
                  "sharing school emails with dad"),
        seo=("how to share school emails with spouse",
             "forwarding school emails to partner"),
        layer="Symptom", priority="Medium", ig_share=7,
        growth_why=(
            "Year-round. Only wins when nothing seasonal is on. The "
            "forwarded-thread screenshot is a save in July."
        ),
        guidance=_g(
            "The product is not 'forward better'. It is both people getting "
            "the same briefing without a 12-email chain.",
            "The 11pm forward. The 'fyi' with no due date. The one that "
            "was actually for tomorrow.",
            "No relationship advice. Do not invent pricing.",
        ),
        ig_format="carousel",
        ig_eyebrow="THE THREAD",
        ig_hook="She forwarded you 12 emails. *That is not a system.*",
        ig_slides=(
            "She forwarded you 12 emails. *That is not a system.*",
            "FYI. No due date. One of them is tomorrow.",
            "You both deserve the same briefing. Nobody copies anyone.",
            "One coffee. Both of you caught up.",
        ),
        ig_caption=(
            "A forwarded newsletter is how the other parent finds out. It "
            "is also how a due date gets lost. DailyNest sends the same "
            "daily briefing to both of you. No 11pm FYI thread."
        ),
    ),
)


# ---------------------------------------------------------------------------
# Pick
# ---------------------------------------------------------------------------

@dataclass
class Pick:
    action: str  # review | publish | draft | none
    title: str
    why: str
    page_id: Optional[str] = None
    page_url: Optional[str] = None
    status: Optional[str] = None
    moment_id: Optional[str] = None
    source: str = "calendar"  # calendar | signal | engine | board | none
    growth_page_id: Optional[str] = None
    guidance: Optional[str] = None
    layer: Optional[str] = None
    priority: Optional[str] = None
    score: float = 0.0
    growth_why: Optional[str] = None
    ig_format: Optional[str] = None
    ig_eyebrow: Optional[str] = None
    ig_hook: Optional[str] = None
    ig_slides: Tuple[str, ...] = ()
    ig_caption: Optional[str] = None
    extra: Dict = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Matching / scoring (pure)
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


def nearest_md(today: date, md: Tuple[int, int]) -> date:
    """Closest calendar date for a (month, day), walking adjacent years."""
    month, day = md
    candidates = []
    for year in (today.year - 1, today.year, today.year + 1):
        try:
            candidates.append(date(year, month, day))
        except ValueError:
            candidates.append(date(year, month, 28))
    return min(candidates, key=lambda d: abs((d - today).days))


def days_from_peak(today: date, moment: Moment) -> int:
    return abs((nearest_md(today, moment.peak) - today).days)


def score_moment(today: date, moment: Moment) -> float:
    """Peak of the window + Instagram shareability. Not 'already written'."""
    peak_score = max(0.0, 40.0 - days_from_peak(today, moment) * 1.5)
    share = moment.ig_share * 4.0
    pri = {"Critical": 12, "High": 8, "Medium": 4, "Low": 0}.get(moment.priority, 0)
    return peak_score + share + pri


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
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return False
    shared = ta & tb
    if not shared:
        return False
    if ta == tb:
        return True
    if any(len(t) >= 8 for t in shared):
        return True
    return len(shared) / len(ta | tb) >= threshold


def _haystack(row: Dict) -> str:
    props = row.get("properties") or {}
    bits = [
        row.get("title") or "",
        props.get("Notes") or "",
        props.get("Title") or "",
        props.get("Name") or "",
        props.get("Reason") or "",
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


def is_founder_hands_on(row: Dict) -> bool:
    notes = (row.get("properties") or {}).get("Notes") or ""
    title = row.get("title") or ""
    return bool(FOUNDER_HANDS_ON_RE.search(f"{title}\n{notes}"))


def pipeline_status(row: Dict) -> str:
    return _normalize_status((row.get("properties") or {}).get("Status"))


def column_from_status(status: str) -> str:
    """Fallback when Column is blank. Never infers Draft this or Publish this."""
    s = _normalize_status(status)
    if s == "Published":
        return COL_LIVE
    if s == "Blocked":
        return COL_PARKED
    if s in ("Ready for Review", "Approved", "Scheduled"):
        return COL_REVIEW
    return COL_IDEAS


def is_board_skip_row(row: Dict) -> bool:
    title = (row.get("title") or "").strip().lower()
    return title in BOARD_SKIP_TITLES


def board_column(row: Dict) -> str:
    raw = ((row.get("properties") or {}).get("Column") or "").strip()
    if raw:
        return raw
    return column_from_status(pipeline_status(row))


def board_rows_in(blog_rows: Sequence[Dict], column: str) -> List[Dict]:
    out: List[Dict] = []
    for row in _sorted_by_number(list(blog_rows)):
        if is_board_skip_row(row):
            continue
        if pipeline_status(row) in SKIP_STATUSES:
            continue
        if board_column(row) == column:
            out.append(row)
    return out


def board_draft_row(blog_rows: Sequence[Dict]) -> Optional[Dict]:
    rows = board_rows_in(blog_rows, COL_DRAFT)
    return rows[0] if rows else None


def board_publish_rows(blog_rows: Sequence[Dict]) -> List[Dict]:
    return board_rows_in(blog_rows, COL_PUBLISH)


def board_schedule_rows(blog_rows: Sequence[Dict]) -> List[Dict]:
    return board_rows_in(blog_rows, COL_SCHEDULE)


def pick_from_board_row(row: Dict, action: str) -> Pick:
    if action == "draft":
        why = "You dragged this to Draft this."
    elif action == "publish":
        why = "You dragged this to Publish this."
    else:
        why = f"This one is in {board_column(row)}."
    return Pick(
        action=action,
        title=row.get("title") or "",
        why=why,
        page_id=row.get("id"),
        page_url=row.get("url"),
        status=pipeline_status(row),
        source="board",
    )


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


def _parse_iso_date(raw: Optional[str]) -> Optional[date]:
    if not raw:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def engine_meta(row: Dict) -> Tuple[Optional[str], Optional[date]]:
    notes = (row.get("properties") or {}).get("Notes") or ""
    m = ENGINE_NOTE_RE.search(notes)
    if not m:
        return None, None
    picked = _parse_iso_date(m.group(2)) if m.lastindex and m.lastindex >= 2 else None
    return m.group(1), picked


def engine_age_days(row: Dict, today: date) -> Optional[int]:
    _mid, picked = engine_meta(row)
    if picked is None:
        return None
    return (today - picked).days


def existing_moment_row(
    blog_rows: Sequence[Dict],
    moment_id: str,
) -> Optional[Dict]:
    """Any board row already stamped with this moment id."""
    for row in blog_rows:
        if is_board_skip_row(row):
            continue
        mid, _picked = engine_meta(row)
        if mid == moment_id:
            return row
    return None


def moment_is_parked(row: Dict) -> bool:
    return (
        board_column(row) == COL_PARKED
        or pipeline_status(row) == "Blocked"
    )


def board_covers_moment(blog_rows: Sequence[Dict], moment: Moment) -> bool:
    if existing_moment_row(blog_rows, moment.id):
        return True
    for row in blog_rows:
        if is_board_skip_row(row):
            continue
        if titles_overlap(moment.title, row.get("title") or ""):
            return True
    return False


def this_weeks_engine_row(
    blog_rows: Sequence[Dict],
    moment_id: str,
    today: date,
) -> Optional[Dict]:
    """Reuse only if we already drafted this moment in the last few days."""
    for row in blog_rows:
        if pipeline_status(row) in SKIP_STATUSES:
            continue
        mid, picked = engine_meta(row)
        if mid != moment_id or picked is None:
            continue
        if 0 <= (today - picked).days <= THIS_WEEK_DAYS:
            return row
    return None


def moment_on_cooldown(
    blog_rows: Sequence[Dict],
    moment_id: str,
    today: date,
) -> bool:
    """Drafted recently-but-not-this-week: pick a different play."""
    for row in blog_rows:
        mid, picked = engine_meta(row)
        if mid != moment_id or picked is None:
            continue
        age = (today - picked).days
        if THIS_WEEK_DAYS < age <= COOLDOWN_DAYS:
            return True
    return False


def signal_date(row: Dict, today: date) -> Optional[date]:
    props = row.get("properties") or {}
    surfaced = _parse_iso_date(props.get("Date Surfaced"))
    if surfaced:
        return surfaced
    created = _parse_iso_date(row.get("created_time") or props.get("created_time"))
    if created:
        return created
    return None


def fresh_competitor_signal(
    growth_rows: Sequence[Dict],
    today: date,
    live_titles: Sequence[str],
) -> Optional[Dict]:
    """Last 14 days, Competitor or Press, not killed. Newest wins."""
    ranked = []
    for row in growth_rows:
        props = row.get("properties") or {}
        if (props.get("Status") or "") in DEAD_SIGNAL:
            continue
        if (props.get("Lane") or "") not in SIGNAL_LANES:
            continue
        when = signal_date(row, today)
        if when is None:
            continue
        age = (today - when).days
        if age < 0 or age > FRESH_SIGNAL_DAYS:
            continue
        name = row.get("title") or props.get("Name") or ""
        if any(titles_overlap(name, live) for live in live_titles):
            continue
        ranked.append((age, row, name, when))
    if not ranked:
        return None
    ranked.sort(key=lambda t: t[0])
    return ranked[0][1]


def signal_score(row: Dict, today: date) -> float:
    when = signal_date(row, today)
    if when is None:
        return 0.0
    age = (today - when).days
    if age <= 5:
        return 72.0  # can beat a medium seasonal; loses to peak September
    if age <= FRESH_SIGNAL_DAYS:
        return 50.0
    return 0.0


def moment_from_signal(row: Dict, today: date) -> Moment:
    props = row.get("properties") or {}
    name = (row.get("title") or props.get("Name") or "A competitor moved").strip()
    reason = (props.get("Reason") or "").strip()
    short = re.sub(r"[^a-z0-9]", "", (row.get("id") or "x").lower())[:8]
    guidance = _g(
        "A competitor or press signal from the last two weeks. Write a NEW "
        "post in Luckie voice. Do not paste the scout notes. Rank for the "
        "parent question the news actually raises.",
        f"Signal title: {name}\n\nWhy it surfaced:\n{reason or '(none given)'}\n\n"
        "One parent scene. Then the honest comparison. DailyNest last.",
        "Do not trash them. Do not invent pricing. No invented testimonials. "
        "Do not copy the Growth Decisions body.",
    )
    generic = STOPWORDS | {
        "school", "email", "emails", "inbox", "reader", "parent", "parents",
        "kids", "kid", "launched", "launch", "just", "from", "with", "about",
        "their", "this", "that", "news", "app", "apps",
    }
    tokens = tuple(
        t for t in _norm(name).split() if len(t) >= 5 and t not in generic
    )[:6]
    keywords = tokens or ("competitor news",)
    return Moment(
        id=f"signal_{short}",
        title=name if not name[:1].isdigit() else name,
        start=(1, 1), end=(12, 31), peak=_md(today),
        keywords=keywords,
        seo=(),
        layer="Trust",
        priority="High",
        ig_share=6,
        growth_why="Fresh competitor or press signal. Write a response, do not ship last July's draft.",
        guidance=guidance,
        ig_format="tile",
        ig_eyebrow="THE DIFFERENCE",
        ig_hook="A calendar can't read an inbox. *That's the whole comparison.*",
        ig_slides=(
            "A calendar can't read an inbox. *That's the whole comparison.*",
        ),
        ig_caption=(
            "Family calendars are beautiful. They still cannot see the email "
            "with picture day, the form due Friday, or the early dismissal. "
            "DailyNest reads that pile and sends one briefing a day."
        ),
    )


def ig_pack_markdown(moment: Moment) -> str:
    slides = "\n".join(f"{i}. {s}" for i, s in enumerate(moment.ig_slides, 1))
    return (
        f"## Instagram (post this with the blog)\n"
        f"Format: {moment.ig_format}\n"
        f"Eyebrow: {moment.ig_eyebrow}\n"
        f"On-tile hook: {moment.ig_hook}\n\n"
        f"Slides:\n{slides}\n\n"
        f"Caption:\n{moment.ig_caption}\n\n"
        f"Designer: {IG_HOUSE_RULES}\n"
    )


def pick_from_moment(moment: Moment, action: str, why: str, score: float,
                     source: str, growth_page_id: Optional[str] = None) -> Pick:
    return Pick(
        action=action,
        title=moment.title,
        why=why,
        moment_id=moment.id,
        source=source,
        guidance=moment.guidance,
        layer=moment.layer,
        priority=moment.priority,
        score=score,
        growth_why=moment.growth_why,
        ig_format=moment.ig_format,
        ig_eyebrow=moment.ig_eyebrow,
        ig_hook=moment.ig_hook,
        ig_slides=moment.ig_slides,
        ig_caption=moment.ig_caption,
        growth_page_id=growth_page_id,
        extra={"seo": list(moment.seo)},
    )


def decorate_pick_from_row(pick: Pick, row: Dict) -> Pick:
    status = pipeline_status(row)
    pick.page_id = row.get("id")
    pick.page_url = row.get("url")
    pick.title = row.get("title") or pick.title
    pick.status = status
    pick.action = "publish" if status == "Approved" else "review"
    pick.source = "engine"
    return pick


def best_growth_play(
    today: date,
    blog_rows: Sequence[Dict],
    growth_rows: Sequence[Dict],
    live_titles: Sequence[str],
    moments: Sequence[Moment] = SEASONAL_MOMENTS,
) -> Optional[Tuple[Moment, float, str, Optional[str]]]:
    """
    Returns (moment, score, source, growth_page_id) or None.
    Source is calendar or signal.
    """
    candidates: List[Tuple[float, Moment, str, Optional[str]]] = []
    for moment in active_moments(today, moments):
        if live_covers_moment(moment, live_titles):
            continue
        sitting = existing_moment_row(blog_rows, moment.id)
        if sitting and moment_is_parked(sitting):
            continue
        if moment_on_cooldown(blog_rows, moment.id, today):
            continue
        candidates.append((score_moment(today, moment), moment, "calendar", None))

    signal_row = fresh_competitor_signal(growth_rows, today, live_titles)
    if signal_row:
        sig = moment_from_signal(signal_row, today)
        if not moment_on_cooldown(blog_rows, sig.id, today):
            if not live_covers_moment(sig, live_titles):
                candidates.append((
                    signal_score(signal_row, today),
                    sig,
                    "signal",
                    signal_row.get("id"),
                ))

    if not candidates:
        return None
    candidates.sort(key=lambda t: t[0], reverse=True)
    score, moment, source, gid = candidates[0]
    return moment, score, source, gid


def choose_pick(
    blog_rows: Sequence[Dict],
    growth_rows: Sequence[Dict],
    today: date,
    live_titles: Optional[Sequence[str]] = None,
    moments: Sequence[Moment] = SEASONAL_MOMENTS,
) -> Pick:
    """Pure decision. No I/O. The weekly run applies this pick."""
    dragged = board_draft_row(blog_rows)
    if dragged:
        return pick_from_board_row(dragged, "draft")

    to_ship = board_publish_rows(blog_rows)
    if to_ship:
        return pick_from_board_row(to_ship[0], "publish")

    live = list(live_titles) if live_titles is not None else _live_titles()
    play = best_growth_play(today, blog_rows, growth_rows, live, moments)
    if not play:
        return Pick(
            action="none",
            title="",
            why="Nothing timely to say this week that we do not already have live.",
            source="none",
        )

    moment, score, source, gid = play
    why = moment.growth_why
    existing = this_weeks_engine_row(blog_rows, moment.id, today)
    if existing:
        pick = pick_from_moment(
            moment, "review",
            f"We already wrote this one this week. {why}",
            score, "engine", gid,
        )
        return decorate_pick_from_row(pick, existing)

    sitting = existing_moment_row(blog_rows, moment.id)
    if sitting and not moment_is_parked(sitting):
        status = pipeline_status(sitting)
        if status == "Approved":
            pick = pick_from_moment(moment, "publish", why, score, source, gid)
        elif status == "Ready for Review":
            pick = pick_from_moment(moment, "review", why, score, source, gid)
        else:
            pick = pick_from_moment(moment, "draft", why, score, source, gid)
        pick.page_id = sitting.get("id")
        pick.page_url = sitting.get("url")
        pick.title = sitting.get("title") or pick.title
        pick.status = status
        return pick

    return pick_from_moment(
        moment, "draft", why, score, source, gid,
    )


# ---------------------------------------------------------------------------
# Apply (I/O)
# ---------------------------------------------------------------------------

def _set_column(notion, page_id: str, column: str) -> None:
    try:
        notion.set_db_property(page_id, "Column", column, "select")
    except Exception as e:
        print(f"[content_engine] Column update failed: {e}")


def already_handed_a_post_this_week(db) -> bool:
    if db is None:
        return False
    try:
        return bool(db.has_recent_draft_event(EVENT_THIS_WEEKS_PICK, days=THIS_WEEK_DAYS))
    except Exception as e:
        print(f"[content_engine] already_handed_a_post_this_week failed: {e}")
        return False


def draft_existing_row(notion, row: Dict, drafter: Optional[Callable] = None) -> Dict:
    """Write the draft onto an existing Blog posts row, then park it in Needs my look."""
    drafter = drafter or _default_drafter()
    result = drafter(
        {
            "id": row["id"],
            "title": row.get("title") or "",
            "url": row.get("url") or "",
        },
        notion=notion,
    ) or {}
    if result.get("status") == "drafted":
        _set_column(notion, row["id"], COL_REVIEW)
    return result


def _note_draft_result(pick: Pick, result: Optional[Dict], *,
                       from_board: bool) -> str:
    """Stamp a successful draft onto the pick. A miss keeps action=draft
    so we never email 'the draft is ready'."""
    status = (result or {}).get("status") or "error"
    if status == "drafted":
        pick.status = "Ready for Review"
        pick.action = "review"
        if from_board:
            pick.why = (
                "You dragged this to Draft this. "
                "The draft is ready for your look."
            )
    return status


def _default_publisher():
    from blog_publisher import publish_post
    return publish_post


def _default_alerter(subject: str, body: str) -> None:
    from notifications import send_alert_email
    send_alert_email(subject, body)


def _notify(alerter, subject: str, body: str) -> None:
    if not alerter:
        return
    try:
        alerter(subject, body)
    except Exception as e:
        print(f"[content_engine] Alert email failed: {e}")


def process_blog_board(
    notion=None,
    db=None,
    today: Optional[date] = None,
    drafter: Optional[Callable] = None,
    publisher: Optional[Callable] = None,
    mailer=None,
    alerter: Optional[Callable] = None,
    live_titles: Optional[Sequence[str]] = None,
    moments: Sequence[Moment] = SEASONAL_MOMENTS,
) -> Dict:
    """
    Daily job. Her drag is the decision.

    Seed new timely Ideas, then Publish this (one card), then Draft this
    (one card). Does not wait for Sunday. Does not mint a seasonal draft.
    """
    today = today or _today()
    if notion is None:
        from notion_api import NotionClient
        notion = NotionClient()
    alerter = alerter or _default_alerter
    mailer = mailer or _default_mailer
    publisher = publisher or _default_publisher()

    out: Dict = {
        "status": "ok",
        "published": None,
        "drafted": None,
        "ideas_added": [],
        "errors": [],
    }

    blog_rows = _sorted_by_number(notion.query_database_pages(BLOG_POSTS_DATABASE_ID))
    try:
        growth_rows = notion.query_database_pages(GROWTH_DECISIONS_DATABASE_ID)
    except Exception as e:
        print(f"[content_engine] Growth Decisions unread: {e}")
        growth_rows = []

    added = seed_topical_ideas(
        notion, blog_rows, growth_rows, today,
        live_titles=live_titles, moments=moments,
    )
    out["ideas_added"] = [
        {"title": r.get("title"), "id": r.get("id")} for r in added
    ]
    if added:
        titles = "\n".join(r.get("title") or "" for r in added)
        from founder_notify import note_quiet
        note_quiet(
            "blog_ideas",
            "New blog ideas on the board",
        )
        print(
            f"[content_engine] quiet ideas n={len(added)}\n{titles}"
        )

    blog_rows = _sorted_by_number(notion.query_database_pages(BLOG_POSTS_DATABASE_ID))
    pubs = board_publish_rows(blog_rows)
    if pubs:
        row = pubs[0]
        status = pipeline_status(row)
        title = row.get("title") or "(untitled)"
        if status not in PUBLISHABLE_STATUSES:
            msg = (
                f"\"{title}\" is in Publish this but is not a finished draft "
                f"(status is {status}). Drag it to Draft this first."
            )
            out["errors"].append({"title": title, "error": msg})
            from founder_notify import with_why
            _notify(
                alerter,
                "Couldn't publish that post yet",
                with_why(
                    msg,
                    "You dragged a card to Publish this that is not a "
                    "finished draft.",
                ),
            )
        else:
            if status == "Ready for Review":
                try:
                    notion.set_db_property(row["id"], "Status", "Approved", "select")
                except Exception as e:
                    print(f"[content_engine] Approve-before-publish failed: {e}")
            try:
                result = publisher(row["id"], notion=notion, db=db, force=True)
            except Exception as e:
                result = {"status": "error", "error": str(e)}
            if result.get("status") == "published":
                out["published"] = {
                    "title": result.get("title") or title,
                    "page_id": row["id"],
                    "commit_sha": result.get("commit_sha"),
                    "note": result.get("note"),
                }
                live = result.get("live_url") or result.get("live_url_after_deploy") or ""
                commit = result.get("commit_url") or ""
                from founder_notify import note_quiet
                note_quiet(
                    "blog_published",
                    f"Published: \"{out['published']['title']}\"",
                )
                print(
                    f"[content_engine] quiet published "
                    f"title={out['published']['title']!r} "
                    f"live={live} commit={commit}"
                )
            else:
                err = (
                    result.get("error")
                    or result.get("message")
                    or str(result)
                )
                out["errors"].append({
                    "title": title,
                    "error": err,
                    "result": result.get("status"),
                })
                from founder_notify import with_why
                _notify(
                    alerter,
                    f"Couldn't publish \"{title}\"",
                    with_why(
                        (
                            f"Couldn't put \"{title}\" on the site. "
                            f"I left the card in Publish this.\n\n{err}"
                        ),
                        "A post you asked to go live did not.",
                    ),
                )

    blog_rows = _sorted_by_number(notion.query_database_pages(BLOG_POSTS_DATABASE_ID))
    dragged = board_draft_row(blog_rows)
    if dragged:
        title = dragged.get("title") or "(untitled)"
        try:
            result = draft_existing_row(notion, dragged, drafter=drafter)
        except Exception as e:
            result = {"status": "error", "error": str(e)}
        if result.get("status") == "drafted":
            pick = pick_from_board_row(dragged, "review")
            pick.status = "Ready for Review"
            pick.why = (
                "You dragged this to Draft this. The draft is ready for your look."
            )
            out["drafted"] = {"title": title, "page_id": dragged["id"]}
            try:
                mailer(pick)
            except Exception as e:
                print(f"[content_engine] Board draft email failed: {e}")
            _log_pick(db, pick, "board_draft applied=drafted")
        else:
            err = result.get("error") or result.get("detail") or str(result)
            out["errors"].append({"title": title, "error": err})
            from founder_notify import with_why
            _notify(
                alerter,
                f"Couldn't draft \"{title}\"",
                with_why(
                    f"I left the card in Draft this.\n\n{err}",
                    "The post did not get written. The board is waiting "
                    "on a draft.",
                ),
            )

    return out


IDEA_SKIP_IDS = frozenset({"forwarded_thread"})
# Quiet logistics can still win a dead Sunday. They do not belong
# on Ideas. If a sister would not screenshot it, keep it under 8.
MIN_IDEA_IG_SHARE = 8


def open_idea_count(blog_rows: Sequence[Dict]) -> int:
    """Real idea cards only. Placeholders do not fill a slot."""
    return len(board_rows_in(blog_rows, COL_IDEAS))


def moment_page_markdown(moment: Moment) -> str:
    seo_line = ", ".join(moment.seo) if moment.seo else ""
    markdown = moment.guidance or ""
    markdown += f"\n## Why this week\n{moment.growth_why}\n"
    if seo_line:
        markdown += f"\n## SEO queries\n{seo_line}\n"
    markdown += "\n" + ig_pack_markdown(moment)
    return markdown


def topical_moments_to_seed(
    today: date,
    blog_rows: Sequence[Dict],
    growth_rows: Sequence[Dict],
    live_titles: Sequence[str],
    moments: Sequence[Moment] = SEASONAL_MOMENTS,
) -> List[Moment]:
    """In-window plays that are not live, not parked, and not already a card."""
    due: List[Tuple[float, Moment]] = []
    for moment in active_moments(today, moments):
        if moment.id in IDEA_SKIP_IDS:
            continue
        if moment.ig_share < MIN_IDEA_IG_SHARE:
            continue
        if live_covers_moment(moment, live_titles):
            continue
        sitting = existing_moment_row(blog_rows, moment.id)
        if sitting and moment_is_parked(sitting):
            continue
        if board_covers_moment(blog_rows, moment):
            continue
        due.append((score_moment(today, moment), moment))

    signal_row = fresh_competitor_signal(growth_rows, today, live_titles)
    if signal_row:
        sig = moment_from_signal(signal_row, today)
        if (
            not live_covers_moment(sig, live_titles)
            and not board_covers_moment(blog_rows, sig)
        ):
            sitting = existing_moment_row(blog_rows, sig.id)
            if not (sitting and moment_is_parked(sitting)):
                due.append((signal_score(signal_row, today), sig))

    due.sort(key=lambda t: t[0], reverse=True)
    return [moment for _score, moment in due]


def create_idea_row(notion, moment: Moment, blog_rows: Sequence[Dict],
                    today: date) -> Dict:
    number = next_title_number(blog_rows)
    title = f"{number}. {moment.title}"
    return notion.create_database_page(
        BLOG_POSTS_DATABASE_ID,
        properties={
            "Title": title,
            "Status": "Queued",
            "Layer": moment.layer or "Symptom",
            "Priority": moment.priority or "Medium",
            "Target word count": TARGET_WORD_COUNT,
            "Notes": (
                f"Created by the weekly content engine ({moment.id}). "
                f"idea={today.isoformat()}"
            ),
            "Column": COL_IDEAS,
        },
        markdown=moment_page_markdown(moment),
    )


def seed_topical_ideas(
    notion,
    blog_rows: Sequence[Dict],
    growth_rows: Sequence[Dict],
    today: date,
    live_titles: Optional[Sequence[str]] = None,
    moments: Sequence[Moment] = SEASONAL_MOMENTS,
) -> List[Dict]:
    """Drop new timely cards into Ideas. Does not call Claude. Idempotent.

    Caps the Ideas column at MAX_OPEN_IDEA_CARDS so the board stays a
    short list, nearest-to-peak first. Park one and a new one can fill.
    """
    live = list(live_titles) if live_titles is not None else _live_titles()
    working = list(blog_rows)
    created: List[Dict] = []
    room = max(0, MAX_OPEN_IDEA_CARDS - open_idea_count(working))
    for moment in topical_moments_to_seed(
        today, working, growth_rows, live, moments,
    )[:room]:
        row = create_idea_row(notion, moment, working, today)
        working.append(row)
        created.append(row)
    return created


def _today(now: Optional[datetime] = None) -> date:
    now = now or datetime.now(DASHBOARD_TZ)
    if now.tzinfo is None:
        now = DASHBOARD_TZ.localize(now)
    return now.astimezone(DASHBOARD_TZ).date()


def this_weeks_thursday(today: date) -> date:
    """Publish target: this week's Thursday, or next Thursday if today is Fri/Sat."""
    delta = (3 - today.weekday()) % 7
    return today + timedelta(days=delta)


def draft_fresh_row(notion, pick: Pick, blog_rows: Sequence[Dict],
                    today: date,
                    drafter: Optional[Callable] = None) -> Dict:
    number = next_title_number(blog_rows)
    title = f"{number}. {pick.title}"
    seo = (pick.extra or {}).get("seo") or []
    seo_line = ", ".join(seo) if seo else ""
    markdown = pick.guidance or ""
    markdown += f"\n## Why this week\n{pick.growth_why or pick.why}\n"
    if seo_line:
        markdown += f"\n## SEO queries\n{seo_line}\n"
    moment = _moment_by_id(pick.moment_id)
    if moment:
        markdown += "\n" + ig_pack_markdown(moment)
    elif pick.ig_hook:
        markdown += (
            f"\n## Instagram (post this with the blog)\n"
            f"Format: {pick.ig_format or 'tile'}\n"
            f"Eyebrow: {pick.ig_eyebrow or ''}\n"
            f"On-tile hook: {pick.ig_hook}\n\n"
            f"Caption:\n{pick.ig_caption or ''}\n\n"
            f"Designer: {IG_HOUSE_RULES}\n"
        )
    picked = today.isoformat()
    created = notion.create_database_page(
        BLOG_POSTS_DATABASE_ID,
        properties={
            "Title": title,
            "Status": "Draft Next",
            "Layer": pick.layer or "Symptom",
            "Priority": pick.priority or "Medium",
            "Target word count": TARGET_WORD_COUNT,
            "Target publish date": this_weeks_thursday(today).isoformat(),
            "Notes": (
                f"Created by the weekly content engine ({pick.moment_id}). "
                f"picked={picked}"
            ),
            "Column": COL_REVIEW,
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


def _moment_by_id(moment_id: Optional[str],
                  moments: Sequence[Moment] = SEASONAL_MOMENTS) -> Optional[Moment]:
    if not moment_id:
        return None
    for moment in moments:
        if moment.id == moment_id:
            return moment
    return None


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
    moments: Sequence[Moment] = SEASONAL_MOMENTS,
) -> Dict:
    """Sunday job. Picks this week's growth play, drafts if needed, emails Alix."""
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

    if allow_write:
        seed_topical_ideas(
            notion, blog_rows, growth_rows, today,
            live_titles=live_titles, moments=moments,
        )
        blog_rows = _sorted_by_number(
            notion.query_database_pages(BLOG_POSTS_DATABASE_ID)
        )

    pick = choose_pick(blog_rows, growth_rows, today, live_titles, moments=moments)
    applied = None
    skip_email = False

    if allow_write and pick.action == "draft":
        if pick.source == "board" and pick.page_id:
            row = next((r for r in blog_rows if r.get("id") == pick.page_id), None)
            if row:
                try:
                    result = draft_existing_row(notion, row, drafter=drafter)
                except Exception as e:
                    print(f"[content_engine] Board draft failed: {e}")
                    result = {"status": "error", "error": str(e)}
                applied = _note_draft_result(pick, result, from_board=True)
                if applied != "drafted":
                    skip_email = True
        elif already_handed_a_post_this_week(db):
            applied = "skipped_already_picked"
            skip_email = True
        elif pick.page_id:
            row = next((r for r in blog_rows if r.get("id") == pick.page_id), None)
            if row:
                try:
                    result = draft_existing_row(notion, row, drafter=drafter)
                except Exception as e:
                    print(f"[content_engine] Sitting draft failed: {e}")
                    result = {"status": "error", "error": str(e)}
                applied = _note_draft_result(pick, result, from_board=False)
                if applied != "drafted":
                    skip_email = True
        else:
            created = draft_fresh_row(
                notion, pick, blog_rows, today, drafter=drafter,
            )
            pick.page_id = created["id"]
            pick.page_url = created.get("url")
            pick.title = created.get("title") or pick.title
            applied = _note_draft_result(
                pick, created.get("draft_result"), from_board=False,
            )
            if applied != "drafted":
                skip_email = True

    email_status = "skipped"
    if allow_write and not skip_email:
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
        "ig_hook": pick.ig_hook,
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
    scheduled = board_schedule_rows(blog_rows)
    if pick.action != "publish" and scheduled:
        already = False
        if db is not None:
            try:
                already = db.has_recent_draft_event(
                    EVENT_SCHEDULE_NUDGE, days=MIDWEEK_NUDGE_DAYS)
            except Exception:
                already = False
        if not already:
            titles = [r.get("title") or "(untitled)" for r in scheduled]
            try:
                from notifications import send_schedule_nudge_email
                send_schedule_nudge_email(titles, BLOG_BOARD_URL)
            except Exception as e:
                print(f"[content_engine] Schedule nudge email failed: {e}")
            try:
                if db is not None:
                    db.insert_draft_event(
                        blog_page_id=scheduled[0].get("id") or "schedule",
                        blog_title=titles[0],
                        event_type=EVENT_SCHEDULE_NUDGE,
                        notes=f"n={len(titles)}",
                    )
            except Exception:
                pass
            return {
                "status": "ok",
                "action": "schedule_nudge",
                "titles": titles,
                "nudge": True,
                "email": "sent",
            }

    if pick.action in ("none", "draft"):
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
        "ig_hook": pick.ig_hook,
    }


def pick_for_dashboard(blog_rows: Sequence[Dict], today: Optional[date] = None) -> Optional[Dict]:
    """What to show on /admin. Her drag beats the growth play."""
    today = today or _today()
    to_ship = board_publish_rows(blog_rows)
    if to_ship:
        pick = pick_from_board_row(to_ship[0], "publish")
    else:
        pick = choose_pick(blog_rows, [], today)
        if not pick or pick.action == "none":
            return None
    return {
        "action": pick.action,
        "title": pick.title,
        "why": pick.growth_why or pick.why,
        "id": pick.page_id,
        "url": pick.page_url,
        "status": pick.status,
        "source": pick.source,
        "ig_hook": pick.ig_hook,
    }
