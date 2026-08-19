"""Weekly content engine — pick one timely post, don't make Alix hunt."""
from datetime import date

import pytest

import content_engine as ce


TODAY = date(2026, 8, 19)  # mid BTS season


def row(title, status, layer="Symptom", priority="High", notes="", id="p1"):
    return {
        "id": id,
        "url": f"https://www.notion.so/{id}",
        "title": title,
        "properties": {
            "Status": status,
            "Layer": layer,
            "Priority": priority,
            "Notes": notes,
            "Title": title,
        },
    }


def growth(name, lane="SEO/Content", status="Approved", reason="", id="g1"):
    return {
        "id": id,
        "url": f"https://www.notion.so/{id}",
        "title": name,
        "properties": {
            "Name": name,
            "Lane": lane,
            "Status": status,
            "Reason": reason,
            "Effort": "Low",
        },
    }


REAL_PILE = [
    row("1. What is DailyNest, is it safe, and can it really read my email",
        "Approved", layer="Trust", priority="Critical", id="p1"),
    row("2. Founder page (BLOCKED on accountability decision)",
        "Blocked", layer="Trust", priority="High", id="p2"),
    row("3. Gmail permissions deep-dive",
        "Approved", layer="Trust", priority="High", id="p3"),
    row("10. What it's actually like to let AI read your Gmail",
        "Ready for Review", layer="Early Adopter", priority="Medium",
        notes="Best press potential. Almost certainly needs Alix's hands-on edit. "
              "First-person founder voice cannot be fully automated.",
        id="p10"),
    row("11. I let AI run my inbox for a month",
        "Ready for Review",
        notes="Finished-by-Alix piece. The system can produce a research-and-outline "
              "foundation but Alix writes the final draft.",
        id="p11"),
    row("16. Milo shut down. The school emails kept coming.",
        "Approved", layer="Trust", priority="Critical", id="p16"),
    row("18. Your school switched to ParentSquare. Your inbox got louder.",
        "Ready for Review", layer="Symptom", priority="High",
        notes="August force-enrollment wave is the timing.", id="p18"),
    row("20. The wall calendar can't read",
        "Blocked", layer="Symptom", priority="Critical", id="p20"),
    row("21. Best Back-to-School Apps for Parents in 2026, Reviewed Honestly (Including Ours)",
        "Ready for Review", layer="Distribution", priority="High", id="p21"),
]


class FakeNotion:
    def __init__(self, blog=None, growth_rows=None, contents=None):
        self.blog = list(blog or [])
        self.growth = list(growth_rows or [])
        self.contents = dict(contents or {})
        self.created = []

    def query_database_pages(self, database_id):
        if database_id == ce.BLOG_POSTS_DATABASE_ID:
            return list(self.blog)
        return list(self.growth)

    def get_page_content(self, page_id):
        return self.contents.get(page_id, "Scout draft already written.")

    def create_database_page(self, database_id, properties, markdown=""):
        row_ = {
            "id": f"new-{len(self.created)+1}",
            "url": "https://www.notion.so/new",
            "title": properties.get("Title"),
            "properties": dict(properties),
        }
        self.created.append({"properties": properties, "markdown": markdown, "row": row_})
        self.blog.append(row_)
        return row_


class FakeDB:
    def __init__(self, recent=False):
        self.events = []
        self.recent = recent

    def insert_draft_event(self, **kwargs):
        self.events.append(kwargs)

    def has_recent_draft_event(self, event_type, days=3, blog_page_id=None):
        return self.recent


# ---------------------------------------------------------------------------
# Pure matching
# ---------------------------------------------------------------------------

def test_in_window_plain_and_wrap():
    assert ce.in_window(date(2026, 8, 19), (8, 1), (9, 20)) is True
    assert ce.in_window(date(2026, 7, 1), (8, 1), (9, 20)) is False
    assert ce.in_window(date(2026, 12, 15), (11, 20), (1, 15)) is True
    assert ce.in_window(date(2026, 1, 10), (11, 20), (1, 15)) is True
    assert ce.in_window(date(2026, 2, 1), (11, 20), (1, 15)) is False


def test_titles_overlap_same_piece():
    assert ce.titles_overlap(
        "ClassDojo notification-overload capture post",
        "22. ClassDojo too many notifications",
    )
    assert not ce.titles_overlap(
        "DailyNest vs Sense",
        "Best back-to-school apps for parents this year",
    )


def test_founder_hands_on_rows_are_skipped():
    assert ce.is_founder_hands_on(REAL_PILE[3]) is True
    assert ce.is_founder_hands_on(REAL_PILE[4]) is True
    assert ce.is_founder_hands_on(REAL_PILE[-1]) is False


def test_aug_19_picks_bts_apps_from_the_real_pile():
    pick = ce.pick_from_pipeline(REAL_PILE, TODAY)
    assert pick is not None
    assert pick.action == "review"
    assert "Back-to-School Apps" in pick.title
    assert pick.page_id == "p21"
    assert pick.moment_id == "back_to_school_apps"


def test_blocked_and_published_never_win():
    pile = [
        row("21. Best Back-to-School Apps", "Blocked", id="blocked"),
        row("18. ParentSquare too many notifications", "Published", id="pub"),
    ]
    assert ce.pick_from_pipeline(pile, TODAY) is None


def test_approved_in_season_is_publish_not_review():
    pile = [
        row("18. Your school switched to ParentSquare. Your inbox got louder.",
            "Approved", id="p18"),
        row("21. Best Back-to-School Apps for Parents in 2026",
            "Ready for Review", id="p21"),
    ]
    pick = ce.pick_from_pipeline(pile, TODAY)
    # Both in season; Approved scores higher.
    assert pick.page_id == "p18"
    assert pick.action == "publish"


def test_choose_pick_does_not_stage_when_in_season_draft_exists():
    growth_rows = [
        growth("ClassDojo notification-overload capture post", id="g-dojo"),
    ]
    pick = ce.choose_pick(REAL_PILE, growth_rows, TODAY, live_titles=[])
    assert pick.source == "pipeline"
    assert pick.page_id == "p21"
    assert pick.action == "review"


def test_choose_pick_stages_approved_growth_when_pile_has_no_seasonal():
    pile = [
        row("1. What is DailyNest", "Approved", layer="Trust",
            priority="Critical", id="p1"),
    ]
    growth_rows = [
        growth("ClassDojo notification-overload capture post",
               reason="August force-enrollment.", id="g-dojo"),
        growth("Atlanta Parent Magazine pitch", lane="Press", id="g-press"),
    ]
    pick = ce.choose_pick(pile, growth_rows, TODAY, live_titles=["DailyNest vs Cozi"])
    assert pick.action == "stage"
    assert pick.growth_page_id == "g-dojo"
    assert "ClassDojo" in pick.title


def test_press_lane_is_not_a_blog_candidate():
    assert ce.unmatched_growth_rows(
        [growth("Atlanta pitch", lane="Press")],
        [],
    ) == []


def test_growth_already_in_pipeline_is_not_restaged():
    pile = [row("18. Your school switched to ParentSquare. Your inbox got louder.",
                "Ready for Review", id="p18")]
    growth_rows = [growth("ParentSquare inbox-overload capture post")]
    assert ce.unmatched_growth_rows(growth_rows, pile) == []


def test_calendar_gap_when_nothing_covers_the_moment():
    moment = ce.calendar_gap(
        TODAY,
        blog_rows=[row("1. What is DailyNest", "Approved", id="p1")],
        live_titles=["DailyNest vs Cozi"],
    )
    assert moment is not None
    assert moment.id in {
        "back_to_school_apps", "school_app_overload", "first_week_overload",
        "fall_sports",
    }


def test_calendar_gap_skips_moments_already_live():
    moment = ce.calendar_gap(
        date(2026, 1, 10),
        blog_rows=[],
        live_titles=["How to organize school emails without a new system"],
    )
    # new_year_inbox matches "organize school"
    if moment is not None:
        assert moment.id != "new_year_inbox"


def test_choose_pick_drafts_seasonal_gap_when_pile_and_growth_are_empty():
    pick = ce.choose_pick([], [], TODAY, live_titles=["DailyNest vs Cozi"])
    assert pick.action == "draft"
    assert pick.source == "calendar"
    assert pick.guidance
    assert pick.layer in {"Distribution", "Symptom"}


def test_choose_pick_falls_back_to_evergreen_approved():
    pile = [row("1. What is DailyNest", "Approved", layer="Trust",
                priority="Critical", id="p1")]
    # January 10 after new_year might still be active — use a dead week.
    dead = date(2026, 7, 20)  # between summer logistics end (7/15) and BTS (8/1)
    pick = ce.choose_pick(pile, [], dead, live_titles=["Camp packing list"])
    assert pick.action == "publish"
    assert pick.page_id == "p1"
    assert pick.extra.get("evergreen") is True


def test_next_title_number():
    assert ce.next_title_number(REAL_PILE) == 22
    assert ce.next_title_number([]) == 1


# ---------------------------------------------------------------------------
# Engine I/O with fakes
# ---------------------------------------------------------------------------

def test_weekly_engine_emails_the_bts_pick_and_does_not_create_another_draft():
    notion = FakeNotion(blog=REAL_PILE, growth_rows=[
        growth("ClassDojo notification-overload capture post"),
    ])
    db = FakeDB()
    mailed = []

    result = ce.run_weekly_engine(
        notion=notion, db=db, today=TODAY,
        mailer=lambda p: mailed.append(p),
        live_titles=["DailyNest vs Cozi"],
        allow_write=True,
    )
    assert result["action"] == "review"
    assert "Back-to-School Apps" in result["title"]
    assert notion.created == []
    assert len(mailed) == 1
    assert mailed[0].page_id == "p21"
    assert db.events[0]["event_type"] == ce.EVENT_THIS_WEEKS_PICK


def test_weekly_engine_stages_growth_draft_without_calling_claude():
    pile = [row("1. What is DailyNest", "Approved", id="p1")]
    notion = FakeNotion(
        blog=pile,
        growth_rows=[growth("ClassDojo notification-overload capture post",
                            id="g-dojo")],
        contents={"g-dojo": "## ClassDojo is loud\n\nMute it here."},
    )
    drafted = []

    result = ce.run_weekly_engine(
        notion=notion, db=FakeDB(), today=TODAY,
        mailer=lambda p: None,
        drafter=lambda *a, **k: drafted.append(a) or {"status": "drafted"},
        live_titles=["DailyNest vs Cozi"],
        allow_write=True,
    )
    assert drafted == []
    assert len(notion.created) == 1
    created = notion.created[0]
    assert created["properties"]["Status"] == "Ready for Review"
    assert created["properties"]["Title"].startswith("2. ")
    assert "Current Draft" in created["markdown"]
    assert "ClassDojo is loud" in created["markdown"]
    assert result["applied"] == "staged"
    assert result["action"] == "review"


def test_weekly_engine_drafts_a_calendar_gap_through_the_production_drafter():
    notion = FakeNotion(blog=[], growth_rows=[])
    drafted = []

    def fake_drafter(post, notion=None):
        drafted.append(post)
        return {"status": "drafted", "detail": "900 word draft written"}

    result = ce.run_weekly_engine(
        notion=notion, db=FakeDB(), today=TODAY,
        mailer=lambda p: None,
        drafter=fake_drafter,
        live_titles=["DailyNest vs Cozi"],
        allow_write=True,
    )
    assert result["applied"] == "drafted"
    assert len(drafted) == 1
    assert drafted[0]["title"].startswith("1. ")
    assert notion.created[0]["properties"]["Status"] == "Draft Next"


def test_midweek_nudge_skips_when_pick_was_recent():
    out = ce.maybe_midweek_nudge(
        notion=FakeNotion(blog=REAL_PILE),
        db=FakeDB(recent=True),
        today=TODAY,
        mailer=lambda p: (_ for _ in ()).throw(AssertionError("should not mail")),
    )
    assert out["status"] == "skipped"
    assert out["reason"] == "picked recently"


def test_midweek_nudge_does_not_draft():
    mailed = []
    out = ce.maybe_midweek_nudge(
        notion=FakeNotion(blog=[], growth_rows=[]),
        db=FakeDB(recent=False),
        today=TODAY,
        mailer=lambda p: mailed.append(p),
    )
    assert out["status"] == "skipped"
    assert mailed == []


def test_midweek_nudge_resends_a_shippable_pick():
    mailed = []
    out = ce.maybe_midweek_nudge(
        notion=FakeNotion(blog=REAL_PILE),
        db=FakeDB(recent=False),
        today=TODAY,
        mailer=lambda p: mailed.append(p),
    )
    assert out["status"] == "ok"
    assert out["nudge"] is True
    assert "Back-to-School Apps" in out["title"]
    assert len(mailed) == 1


def test_kill_switch_defaults_on(monkeypatch):
    monkeypatch.delenv("CONTENT_ENGINE_ENABLED", raising=False)
    assert ce.content_engine_enabled() is True
    monkeypatch.setenv("CONTENT_ENGINE_ENABLED", "0")
    assert ce.content_engine_enabled() is False
    monkeypatch.setenv("CONTENT_ENGINE_ENABLED", "off")
    assert ce.content_engine_enabled() is False


def test_flag_registered():
    src = open("web_server.py", encoding="utf-8").read()
    assert "('CONTENT_ENGINE_ENABLED', 'killsw', None)" in src
    assert "CONTENT_ENGINE_ENABLED" in src


def test_this_weeks_email_says_publish_when_approved(monkeypatch):
    sent = []

    def fake_send(to, subject, html, text_body=None):
        sent.append({"to": to, "subject": subject, "text": text_body})

    monkeypatch.setattr("notifications.send_email", fake_send)
    import notifications
    pick = ce.Pick(
        action="publish",
        title="16. Milo shut down. The school emails kept coming.",
        why="Milo search is still live.",
        page_url="https://www.notion.so/milo",
    )
    notifications.send_this_weeks_post_email(pick)
    assert sent[0]["subject"].startswith("Publish this week:")
    assert "do not need to go looking" in sent[0]["text"]
    assert "https://www.notion.so/milo" in sent[0]["text"]
    assert "https://dailynest.io/admin" in sent[0]["text"]


def test_dashboard_pick_uses_pipeline_only():
    shown = ce.pick_for_dashboard(REAL_PILE, today=TODAY)
    assert shown["id"] == "p21"
    assert shown["action"] == "review"


def test_aug_19_full_live_pile_still_picks_bts_apps():
    """The real Blog posts DB as of 2026-08-19, not the shortened fixture."""
    pile = [
        row("1. What is DailyNest, is it safe, and can it really read my email",
            "Approved", layer="Trust", priority="Critical", id="p1"),
        row("2. Founder page (BLOCKED on accountability decision)",
            "Blocked", layer="Trust", priority="High", id="p2"),
        row("3. Gmail permissions deep-dive",
            "Approved", layer="Trust", priority="High", id="p3"),
        row("4. A taxonomy of school emails, ranked by urgency",
            "Ready for Review", layer="Distribution", priority="High", id="p4"),
        row("5. The six moments of parental email shame",
            "Ready for Review", layer="Distribution", priority="High", id="p5"),
        row("6. A week in one working parent's inbox",
            "Ready for Review", layer="Distribution", priority="High", id="p6"),
        row("7. Why the mental load framing undersells what working parents manage",
            "Ready for Review", layer="Distribution", priority="Medium",
            notes="Highest upside, needs Alix's voice the most.", id="p7"),
        row("8. Why I keep missing school deadlines",
            "Ready for Review", layer="Symptom", priority="Medium", id="p8"),
        row("9. How to organize school emails without a new system",
            "Ready for Review", layer="Symptom", priority="Medium", id="p9"),
        row("10. What it's actually like to let AI read your Gmail",
            "Ready for Review", layer="Early Adopter", priority="Medium",
            notes="First-person founder voice cannot be fully automated.", id="p10"),
        row("11. I let AI run my inbox for a month",
            "Ready for Review",
            notes="Finished-by-Alix piece. Alix writes the final draft.", id="p11"),
        row("12. DailyNest vs Cozi", "Published", layer="Trust", id="p12"),
        row("13. DailyNest vs Maple",
            "Ready for Review", layer="Trust", priority="High", id="p13"),
        row("14. DailyNest vs Hearth Display",
            "Ready for Review", layer="Trust", priority="High", id="p14"),
        row("15. DailyNest vs Skylight Calendar", "Published", id="p15"),
        row("16. Milo shut down. The school emails kept coming.",
            "Approved", layer="Trust", priority="Critical", id="p16"),
        row("17. DailyNest vs Sense",
            "Approved", layer="Trust", priority="High", id="p17"),
        row("18. Your school switched to ParentSquare. Your inbox got louder.",
            "Ready for Review", layer="Symptom", priority="High", id="p18"),
        row("19. DailyNest vs Ohai", "Published", id="p19"),
        row("20. The wall calendar can't read", "Blocked", id="p20"),
        row("21. Best Back-to-School Apps for Parents in 2026, Reviewed Honestly (Including Ours)",
            "Ready for Review", layer="Distribution", priority="High", id="p21"),
    ]
    pick = ce.pick_from_pipeline(pile, TODAY)
    assert pick is not None
    assert pick.page_id == "p21"
    assert pick.action == "review"


def test_dry_run_does_not_mail_or_create():
    notion = FakeNotion(blog=REAL_PILE)
    mailed = []
    result = ce.run_weekly_engine(
        notion=notion, db=FakeDB(), today=TODAY,
        mailer=lambda p: mailed.append(p),
        live_titles=["DailyNest vs Cozi"],
        allow_write=False,
    )
    assert result["action"] == "review"
    assert "Back-to-School Apps" in result["title"]
    assert result["email"] == "skipped"
    assert mailed == []
    assert notion.created == []


def test_run_blog_cron_honors_kill_switch():
    src = open("blog_drafter.py", encoding="utf-8").read()
    assert "from content_engine import content_engine_enabled, run_weekly_engine" in src
    assert "if not content_engine_enabled():" in src
    assert "return draft_next_post()" in src
    assert "allow_write" in src
    src_ws = open("web_server.py", encoding="utf-8").read()
    assert "allow_write=not dry" in src_ws
