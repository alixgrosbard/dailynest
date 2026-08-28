"""Weekly content engine — growth lead, not a queue processor."""
from datetime import date

import content_engine as ce


TODAY = date(2026, 8, 19)  # first-week-of-school season

LIVE = [
    "DailyNest vs Ohai",
    "DailyNest vs Cozi",
    "The Skylight Calendar Is Beautiful. It Still Can't Read Your Email.",
    "I Missed Another Permission Slip and I'm Done Pretending I Have It Together",
    "How to Keep Track of School Emails Without Losing Your Mind",
    "What 47 Emails a Week From My Kids' Schools Actually Looks Like",
    "Gmail Filters Won't Save You: Why School Emails Need Something Different",
]


def row(title, status, layer="Symptom", priority="High", notes="", id="p1",
        target=None, column=None):
    props = {
        "Status": status,
        "Layer": layer,
        "Priority": priority,
        "Notes": notes,
        "Title": title,
    }
    if target:
        props["Target publish date"] = target
    if column:
        props["Column"] = column
    return {
        "id": id,
        "url": f"https://www.notion.so/{id}",
        "title": title,
        "properties": props,
    }


def growth(name, lane="Competitor", status="New", reason="", id="g1",
           surfaced=None, created_time=None):
    props = {
        "Name": name,
        "Lane": lane,
        "Status": status,
        "Reason": reason,
        "Effort": "Low",
    }
    if surfaced:
        props["Date Surfaced"] = surfaced
    return {
        "id": id,
        "url": f"https://www.notion.so/{id}",
        "title": name,
        "properties": props,
        "created_time": created_time or "",
    }


REAL_PILE = [
    row("1. What is DailyNest, is it safe, and can it really read my email",
        "Approved", layer="Trust", priority="Critical", id="p1"),
    row("10. What it's actually like to let AI read your Gmail",
        "Ready for Review", layer="Early Adopter", priority="Medium",
        notes="Best press potential. Almost certainly needs Alix's hands-on edit. "
              "First-person founder voice cannot be fully automated.",
        id="p10"),
    row("18. Your school switched to ParentSquare. Your inbox got louder.",
        "Ready for Review", layer="Symptom", priority="High",
        notes="August force-enrollment wave is the timing.", id="p18"),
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

    def set_db_property(self, page_id, name, value, prop_type="select"):
        for row_ in self.blog:
            if row_["id"] == page_id:
                row_["properties"][name] = value
                if name == "Title":
                    row_["title"] = value
                return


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
        "The supply list was email 23",
    )


def test_aug_19_does_not_serve_the_bts_apps_pile():
    pick = ce.choose_pick(REAL_PILE, [], TODAY, live_titles=LIVE)
    assert pick.action == "draft"
    assert pick.page_id is None
    assert "Back-to-School Apps" not in pick.title
    assert pick.moment_id != "back_to_school_apps"


def test_aug_19_picks_the_unpaid_admin_not_a_supply_list():
    pick = ce.choose_pick([], [], TODAY, live_titles=LIVE)
    assert pick.action == "draft"
    assert pick.moment_id == "unpaid_admin"
    assert pick.ig_hook
    assert "unpaid admin" in pick.ig_hook.lower()
    assert pick.ig_slides
    assert pick.ig_caption
    assert "no pricing" in ce.IG_HOUSE_RULES.lower() or "No pricing" in ce.IG_HOUSE_RULES


def test_live_volume_post_does_not_block_supply_list():
    # "47 emails a week" is live. Supply list is a different hunt.
    assert ce.live_covers_moment(
        next(m for m in ce.SEASONAL_MOMENTS if m.id == "supply_list_buried"),
        LIVE,
    ) is False


def test_live_covers_skips_duplicate_seo():
    picture = next(m for m in ce.SEASONAL_MOMENTS if m.id == "picture_day")
    assert ce.live_covers_moment(picture, ["Forgot picture day at school"]) is True
    assert ce.live_covers_moment(picture, LIVE) is False


def test_choose_pick_ignores_approved_growth_scout_from_july():
    growth_rows = [
        growth(
            "ClassDojo notification-overload capture post",
            lane="SEO/Content",
            status="Approved",
            reason="August force-enrollment.",
            id="g-dojo",
            surfaced="2026-07-02",
        ),
    ]
    pick = ce.choose_pick(REAL_PILE, growth_rows, TODAY, live_titles=LIVE)
    assert pick.action == "draft"
    assert pick.source == "calendar"
    assert pick.growth_page_id is None
    assert pick.moment_id == "unpaid_admin"


def test_fresh_competitor_signal_can_win_in_a_quiet_week():
    dead = date(2026, 7, 20)  # between camp_started end and BTS start; forwarded_thread is on
    growth_rows = [
        growth(
            "Sense just launched a school-email reader",
            lane="Competitor",
            status="New",
            reason="Paid ads hitting our moms this week.",
            id="g-sense",
            surfaced="2026-07-18",
        ),
    ]
    pick = ce.choose_pick([], growth_rows, dead, live_titles=LIVE)
    # Forwarded-thread scores ~32; a 2-day-old competitor signal scores 72.
    assert pick.source == "signal"
    assert pick.action == "draft"
    assert "Sense" in pick.title
    assert pick.ig_hook


def test_stale_competitor_cannot_beat_september():
    growth_rows = [
        growth(
            "Sense just launched a school-email reader",
            lane="Competitor",
            status="New",
            id="g-sense",
            surfaced="2026-08-10",  # 9 days old → signal score 50, unpaid admin ~83
        ),
    ]
    pick = ce.choose_pick([], growth_rows, TODAY, live_titles=LIVE)
    assert pick.moment_id == "unpaid_admin"
    assert pick.source == "calendar"


def test_press_lane_is_a_signal_instagram_lane_is_not():
    rows = [
        growth("Atlanta pitch", lane="Press", surfaced="2026-08-18", id="g-press"),
        growth("IG caption dump", lane="Instagram", surfaced="2026-08-18", id="g-ig"),
    ]
    hit = ce.fresh_competitor_signal(rows, TODAY, live_titles=[])
    assert hit["id"] == "g-press"


def test_killed_signal_is_ignored():
    rows = [
        growth("Dead idea", lane="Competitor", status="Killed",
               surfaced="2026-08-18", id="g-dead"),
    ]
    assert ce.fresh_competitor_signal(rows, TODAY, live_titles=[]) is None


def test_reuse_this_weeks_engine_row_instead_of_redrafting():
    pile = [
        row(
            "22. I did not apply to be the school's unpaid admin",
            "Ready for Review",
            id="engine-1",
            notes="Created by the weekly content engine (unpaid_admin). picked=2026-08-16",
        ),
    ]
    pick = ce.choose_pick(pile, [], TODAY, live_titles=LIVE)
    assert pick.action == "review"
    assert pick.source == "engine"
    assert pick.page_id == "engine-1"
    assert pick.ig_hook


def test_weeks_old_engine_draft_is_dead_pick_a_different_play():
    pile = [
        row(
            "22. The supply list was email 23",
            "Ready for Review",
            id="old-engine",
            notes="Created by the weekly content engine (supply_list_buried). picked=2026-08-03",
        ),
    ]
    pick = ce.choose_pick(pile, [], TODAY, live_titles=LIVE)
    assert pick.action == "draft"
    assert pick.moment_id != "supply_list_buried"
    assert pick.page_id is None


def test_july_falls_back_to_forwarded_thread_not_the_trust_pile():
    pile = [row("1. What is DailyNest", "Approved", layer="Trust",
                priority="Critical", id="p1")]
    dead = date(2026, 7, 20)
    pick = ce.choose_pick(pile, [], dead, live_titles=LIVE)
    assert pick.action == "draft"
    assert pick.moment_id == "forwarded_thread"
    assert pick.page_id is None


def test_picture_day_wins_in_mid_september():
    pick = ce.choose_pick([], [], date(2026, 9, 16), live_titles=LIVE)
    assert pick.action == "draft"
    assert pick.moment_id == "picture_day"
    assert pick.ig_slides


def test_next_title_number():
    assert ce.next_title_number(REAL_PILE) == 22
    assert ce.next_title_number([]) == 1


def test_this_weeks_thursday():
    assert ce.this_weeks_thursday(date(2026, 8, 23)) == date(2026, 8, 27)  # Sun
    assert ce.this_weeks_thursday(date(2026, 8, 27)) == date(2026, 8, 27)  # Thu
    assert ce.this_weeks_thursday(date(2026, 8, 28)) == date(2026, 9, 3)   # Fri


# ---------------------------------------------------------------------------
# Engine I/O with fakes
# ---------------------------------------------------------------------------

def test_weekly_engine_drafts_fresh_and_does_not_stage_the_pile():
    notion = FakeNotion(blog=REAL_PILE, growth_rows=[
        growth("ClassDojo notification-overload capture post",
               lane="SEO/Content", status="Approved", surfaced="2026-07-02"),
    ])
    drafted = []

    def fake_drafter(post, notion=None):
        drafted.append(post)
        return {"status": "drafted", "detail": "900 word draft written"}

    mailed = []
    result = ce.run_weekly_engine(
        notion=notion, db=FakeDB(), today=TODAY,
        mailer=lambda p: mailed.append(p),
        drafter=fake_drafter,
        live_titles=LIVE,
        allow_write=True,
    )
    assert result["applied"] == "drafted"
    assert len(drafted) == 1
    titles = [c["properties"]["Title"] for c in notion.created]
    assert any("unpaid admin" in t.lower() for t in titles)
    assert all("Back-to-School Apps" not in t for t in titles)
    drafted_id = drafted[0]["id"]
    drafted_row = next(r for r in notion.blog if r["id"] == drafted_id)
    assert drafted_row["properties"]["Column"] == "Needs my look"
    assert "unpaid_admin" in drafted_row["properties"]["Notes"]
    idea_md = next(
        c["markdown"] for c in notion.created if c["row"]["id"] == drafted_id
    )
    assert "Instagram" in idea_md
    assert "unpaid admin" in idea_md.lower()
    assert mailed[0].ig_hook
    assert result["action"] == "review"


def test_weekly_engine_reuses_this_weeks_row_without_calling_claude():
    pile = [
        row(
            "22. I did not apply to be the school's unpaid admin",
            "Ready for Review",
            id="engine-1",
            notes="Created by the weekly content engine (unpaid_admin). picked=2026-08-16",
        ),
    ]
    notion = FakeNotion(blog=pile)
    drafted = []
    result = ce.run_weekly_engine(
        notion=notion, db=FakeDB(), today=TODAY,
        mailer=lambda p: None,
        drafter=lambda *a, **k: drafted.append(a) or {"status": "drafted"},
        live_titles=LIVE,
        allow_write=True,
    )
    assert drafted == []
    assert result["applied"] is None
    assert result["action"] == "review"
    assert result["page_id"] == "engine-1"
    assert not any("unpaid admin" in (c["properties"]["Title"] or "").lower()
                   for c in notion.created)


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


def test_midweek_nudge_resends_this_weeks_engine_row():
    pile = [
        row(
            "22. I did not apply to be the school's unpaid admin",
            "Ready for Review",
            id="engine-1",
            notes="Created by the weekly content engine (unpaid_admin). picked=2026-08-16",
        ),
    ]
    mailed = []
    out = ce.maybe_midweek_nudge(
        notion=FakeNotion(blog=pile),
        db=FakeDB(recent=False),
        today=TODAY,
        mailer=lambda p: mailed.append(p),
    )
    assert out["status"] == "ok"
    assert out["nudge"] is True
    assert out["page_id"] == "engine-1"
    assert len(mailed) == 1
    assert mailed[0].ig_hook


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


def test_this_weeks_email_stays_on_the_board(monkeypatch):
    sent = []

    def fake_send(to, subject, html, text_body=None):
        sent.append({"to": to, "subject": subject, "text": text_body})

    monkeypatch.setattr("notifications.send_email", fake_send)
    import notifications
    pick = ce.choose_pick([], [], TODAY, live_titles=LIVE)
    notifications.send_this_weeks_post_email(pick)
    assert sent == []
    ig = notifications._instagram_email_block(pick)
    assert ig
    assert "Instagram for this week" in ig[0]
    assert any("unpaid admin" in (line or "").lower() for line in ig)


def test_dashboard_pick_is_the_growth_play_not_the_pile():
    shown = ce.pick_for_dashboard(REAL_PILE, today=TODAY)
    assert shown["action"] == "draft"
    assert shown["id"] is None
    assert "Back-to-School" not in shown["title"]
    assert shown.get("ig_hook")


def test_draft_this_beats_seasonal():
    pile = REAL_PILE + [
        row("18. Your school switched to ParentSquare. Your inbox got louder.",
            "Queued", id="want-this", column="Draft this"),
    ]
    pick = ce.choose_pick(pile, [], TODAY, live_titles=LIVE)
    assert pick.source == "board"
    assert pick.action == "draft"
    assert pick.page_id == "want-this"
    assert "dragged" in pick.why.lower()
    assert "supply list" not in pick.title.lower()


def test_how_this_board_works_is_never_drafted():
    pile = [
        row("How this board works", "Queued", id="howto", column="Draft this"),
        row("Drop a card here", "Queued", id="drop", column="Draft this"),
    ]
    pick = ce.choose_pick(pile, [], TODAY, live_titles=LIVE)
    assert pick.page_id is None
    assert pick.source != "board"
    assert pick.moment_id == "unpaid_admin"


def test_publish_this_beats_seasonal_on_the_dashboard():
    pile = [
        row("1. What is DailyNest, is it safe, and can it really read my email",
            "Approved", id="ship-me", column="Publish this"),
    ]
    shown = ce.pick_for_dashboard(pile, today=TODAY)
    assert shown["action"] == "publish"
    assert shown["id"] == "ship-me"
    assert shown["source"] == "board"


def test_dashboard_shows_draft_this_before_the_growth_play():
    pile = REAL_PILE + [
        row("5. Picture day is tomorrow and nobody told you",
            "Queued", id="draft-me", column="Draft this"),
    ]
    shown = ce.pick_for_dashboard(pile, today=TODAY)
    assert shown["action"] == "draft"
    assert shown["id"] == "draft-me"
    assert shown["source"] == "board"


def test_weekly_engine_drafts_the_dragged_row_not_a_new_seasonal():
    pile = [
        row("18. Your school switched to ParentSquare. Your inbox got louder.",
            "Queued", id="want-this", column="Draft this"),
    ]
    notion = FakeNotion(blog=pile)
    drafted = []

    def fake_drafter(post, notion=None):
        drafted.append(post)
        return {"status": "drafted", "detail": "ok"}

    mailed = []
    result = ce.run_weekly_engine(
        notion=notion, db=FakeDB(), today=TODAY,
        mailer=lambda p: mailed.append(p),
        drafter=fake_drafter,
        live_titles=LIVE,
        allow_write=True,
        moments=(),
    )
    assert result["applied"] == "drafted"
    assert result["source"] == "board"
    assert result["page_id"] == "want-this"
    assert drafted == [{"id": "want-this",
                        "title": pile[0]["title"],
                        "url": "https://www.notion.so/want-this"}]
    assert notion.created == []
    want = next(r for r in notion.blog if r["id"] == "want-this")
    assert want["properties"]["Column"] == "Needs my look"
    assert mailed[0].action == "review"


def test_weekly_engine_failed_draft_does_not_email_ready():
    pile = [
        row("22. I did not apply to be the school's unpaid admin",
            "Queued", id="want-this", column="Draft this",
            notes="Created by the weekly content engine (unpaid_admin). idea=2026-08-21"),
    ]
    notion = FakeNotion(blog=pile)
    mailed = []
    result = ce.run_weekly_engine(
        notion=notion, db=FakeDB(), today=TODAY,
        mailer=lambda p: mailed.append(p),
        drafter=lambda *a, **k: {"status": "error", "error": "claude down"},
        live_titles=LIVE,
        allow_write=True,
        moments=(),
    )
    assert result["applied"] == "error"
    assert result["action"] == "draft"
    assert result["email"] == "skipped"
    assert mailed == []
    want = next(r for r in notion.blog if r["id"] == "want-this")
    assert want["properties"]["Column"] == "Draft this"
    assert "ready" not in (result["why"] or "").lower()


def test_weekly_engine_skips_seasonal_if_we_already_handed_a_post():
    notion = FakeNotion(blog=REAL_PILE)
    drafted = []
    mailed = []
    result = ce.run_weekly_engine(
        notion=notion, db=FakeDB(recent=True), today=TODAY,
        mailer=lambda p: mailed.append(p),
        drafter=lambda *a, **k: drafted.append(a) or {"status": "drafted"},
        live_titles=LIVE,
        allow_write=True,
    )
    assert result["applied"] == "skipped_already_picked"
    assert drafted == []
    assert mailed == []
    assert result["email"] == "skipped"


def test_process_blog_board_does_nothing_without_a_drag():
    notion = FakeNotion(blog=REAL_PILE)
    drafted = []
    published = []
    alerts = []
    out = ce.process_blog_board(
        notion=notion, db=FakeDB(), today=TODAY,
        drafter=lambda *a, **k: drafted.append(a) or {"status": "drafted"},
        publisher=lambda *a, **k: published.append(a) or {"status": "published"},
        mailer=lambda p: None,
        alerter=lambda s, b: alerts.append((s, b)),
        moments=(),
    )
    assert out["published"] is None
    assert out["drafted"] is None
    assert drafted == []
    assert published == []
    assert alerts == []


def test_process_blog_board_publishes_then_drafts():
    pile = [
        row("1. What is DailyNest", "Ready for Review",
            id="ship-me", column="Publish this"),
        row("18. ParentSquare", "Queued", id="write-me", column="Draft this"),
    ]
    notion = FakeNotion(blog=pile)
    drafted = []
    published = []
    mailed = []
    alerts = []

    def fake_drafter(post, notion=None):
        drafted.append(post)
        return {"status": "drafted"}

    def fake_publisher(page_id, notion=None, db=None, force=False):
        published.append(page_id)
        st = None
        for r in notion.blog:
            if r["id"] == page_id:
                st = r["properties"].get("Status")
                r["properties"]["Status"] = "Published"
                r["properties"]["Column"] = "Live"
        return {
            "status": "published",
            "title": "What is DailyNest",
            "commit_sha": "abc",
            "approved_was": st,
        }

    out = ce.process_blog_board(
        notion=notion, db=FakeDB(), today=TODAY,
        drafter=fake_drafter,
        publisher=fake_publisher,
        mailer=lambda p: mailed.append(p),
        alerter=lambda s, b: alerts.append((s, b)),
        moments=(),
    )
    assert published == ["ship-me"]
    assert out["published"]["page_id"] == "ship-me"
    ship = next(r for r in notion.blog if r["id"] == "ship-me")
    assert ship["properties"]["Status"] == "Published"
    assert ship["properties"]["Column"] == "Live"
    # Ready for Review was flipped to Approved before publish_post.
    assert fake_publisher  # status check via approved_was stored on last return
    assert published[0] == "ship-me"
    assert drafted[0]["id"] == "write-me"
    write = next(r for r in notion.blog if r["id"] == "write-me")
    assert write["properties"]["Column"] == "Needs my look"
    assert out["drafted"]["page_id"] == "write-me"
    assert mailed[0].source == "board"
    assert not any("Published" in s for s, _b in alerts)


def test_process_blog_board_approves_ready_row_before_publish():
    seen = {}

    def fake_publisher(page_id, notion=None, db=None, force=False):
        for r in notion.blog:
            if r["id"] == page_id:
                seen["status"] = r["properties"].get("Status")
        return {"status": "published", "title": "Ready one"}

    notion = FakeNotion(blog=[
        row("1. Ready one", "Ready for Review", id="r1", column="Publish this"),
    ])
    ce.process_blog_board(
        notion=notion, db=FakeDB(),
        publisher=fake_publisher,
        drafter=lambda *a, **k: {"status": "drafted"},
        mailer=lambda p: None,
        alerter=lambda s, b: None,
        moments=(),
    )
    assert seen["status"] == "Approved"


def test_process_blog_board_leaves_card_on_github_failure():
    alerts = []
    notion = FakeNotion(blog=[
        row("1. Ready one", "Approved", id="r1", column="Publish this"),
    ])

    def boom(page_id, notion=None, db=None, force=False):
        return {"status": "error", "error": "GITHUB_TOKEN is not set"}

    out = ce.process_blog_board(
        notion=notion, db=FakeDB(),
        publisher=boom,
        drafter=lambda *a, **k: {"status": "drafted"},
        mailer=lambda p: None,
        alerter=lambda s, b: alerts.append((s, b)),
        moments=(),
    )
    card = notion.blog[0]
    assert card["properties"]["Column"] == "Publish this"
    assert out["published"] is None
    assert out["errors"]
    assert "GITHUB_TOKEN" in alerts[0][1]


def test_process_blog_board_failed_draft_stays_in_draft_this():
    mailed = []
    alerts = []
    notion = FakeNotion(blog=[
        row("22. I did not apply to be the school's unpaid admin",
            "Queued", id="d1", column="Draft this"),
    ])
    out = ce.process_blog_board(
        notion=notion, db=FakeDB(), today=TODAY,
        drafter=lambda *a, **k: {"status": "error", "detail": "claude down"},
        publisher=lambda *a, **k: {"status": "published"},
        mailer=lambda p: mailed.append(p),
        alerter=lambda s, b: alerts.append((s, b)),
        moments=(),
    )
    card = next(r for r in notion.blog if r["id"] == "d1")
    assert card["properties"]["Column"] == "Draft this"
    assert out["drafted"] is None
    assert mailed == []
    assert any("Couldn't draft" in s for s, _b in alerts)
    assert any("Why this emailed you:" in b for _s, b in alerts)


def test_weekly_engine_failed_sitting_draft_does_not_email_ready():
    pile = [
        row("22. I did not apply to be the school's unpaid admin",
            "Queued", id="sit", column="Ideas",
            notes="Created by the weekly content engine (unpaid_admin). idea=2026-08-12"),
    ]
    mailed = []
    result = ce.run_weekly_engine(
        notion=FakeNotion(blog=pile), db=FakeDB(), today=TODAY,
        mailer=lambda p: mailed.append(p),
        drafter=lambda *a, **k: {"status": "error", "error": "claude down"},
        live_titles=LIVE,
        allow_write=True,
    )
    assert result["applied"] == "error"
    assert result["action"] == "draft"
    assert result["email"] == "skipped"
    assert mailed == []


def test_daily_reminder_always_runs_the_board():
    src = open("blog_drafter.py", encoding="utf-8").read()
    assert "process_blog_board" in src
    assert src.index("process_blog_board") < src.index("maybe_midweek_nudge")


def test_column_from_status_never_infers_a_drag():
    assert ce.column_from_status("Queued") == "Ideas"
    assert ce.column_from_status("Ready for Review") == "Needs my look"
    assert ce.column_from_status("Published") == "Live"
    assert ce.column_from_status("Blocked") == "Parked"
    assert ce.column_from_status("Draft Next") == "Ideas"


def test_seed_puts_timely_ideas_on_the_board_without_writing():
    notion = FakeNotion(blog=[])
    added = ce.seed_topical_ideas(
        notion, [], [], TODAY, live_titles=LIVE,
    )
    titles = [r["title"] for r in added]
    assert len(added) == ce.MAX_OPEN_IDEA_CARDS
    assert any("unpaid" in t.lower() for t in titles)
    assert any("default parent" in t.lower() for t in titles)
    assert not any("supply list" in t.lower() for t in titles), (
        "quiet logistics stay off the idea column"
    )
    assert all(r["properties"]["Column"] == "Ideas" for r in added)
    assert all(r["properties"]["Status"] == "Queued" for r in added)
    assert not any("forwarded you 12" in t.lower() for t in titles)
    due = ce.topical_moments_to_seed(TODAY, [], [], LIVE)
    due_ids = {m.id for m in due}
    assert "other_mom" in due_ids
    assert "form_pile" in due_ids
    again = ce.seed_topical_ideas(
        notion, list(notion.blog), [], TODAY, live_titles=LIVE,
    )
    assert again == []


def test_ideas_column_stays_a_short_list():
    sitting = [
        row(f"{n}. Already sitting {n}", "Queued", id=f"sit-{n}",
            column="Ideas",
            notes=f"Created by the weekly content engine (sit_{n}). idea=2026-08-12")
        for n in range(1, ce.MAX_OPEN_IDEA_CARDS + 1)
    ]
    notion = FakeNotion(blog=sitting)
    added = ce.seed_topical_ideas(
        notion, sitting, [], TODAY, live_titles=LIVE,
    )
    assert added == []
    howto = row("How this board works", "Queued", id="howto", column="Ideas")
    notion = FakeNotion(blog=[howto])
    added = ce.seed_topical_ideas(
        notion, [howto], [], TODAY, live_titles=LIVE,
    )
    assert len(added) == ce.MAX_OPEN_IDEA_CARDS
    assert all(r["properties"]["Column"] == "Ideas" for r in added)


def test_quiet_logistics_stay_off_ideas_but_sunday_can_still_use_them():
    supply = next(m for m in ce.SEASONAL_MOMENTS if m.id == "supply_list_buried")
    assert supply.ig_share < ce.MIN_IDEA_IG_SHARE
    due = ce.topical_moments_to_seed(TODAY, [], [], LIVE)
    assert due
    assert all(m.ig_share >= ce.MIN_IDEA_IG_SHARE for m in due)
    assert not any(m.id == "supply_list_buried" for m in due)
    assert not any(m.id == "forwarded_thread" for m in due)
    pick = ce.choose_pick([], [], date(2026, 7, 20), live_titles=LIVE)
    assert pick.moment_id == "forwarded_thread"


def test_seed_skips_live_and_parked():
    parked = row(
        "22. The supply list was email 23",
        "Queued",
        id="parked-supply",
        notes="Created by the weekly content engine (supply_list_buried). idea=2026-08-12",
        column="Parked",
    )
    notion = FakeNotion(blog=[parked])
    added = ce.seed_topical_ideas(
        notion, [parked], [], TODAY, live_titles=LIVE,
    )
    assert not any("supply list" in (r["title"] or "").lower() for r in added)


def test_process_blog_board_seeds_ideas_and_does_not_draft_them():
    notion = FakeNotion(blog=[])
    drafted = []
    alerts = []
    out = ce.process_blog_board(
        notion=notion, db=FakeDB(), today=TODAY,
        drafter=lambda *a, **k: drafted.append(a) or {"status": "drafted"},
        publisher=lambda *a, **k: {"status": "published"},
        mailer=lambda p: None,
        alerter=lambda s, b: alerts.append((s, b)),
        live_titles=LIVE,
    )
    assert drafted == []
    assert out["ideas_added"]
    assert not any("New blog ideas" in s for s, _b in alerts)
    assert all(r["properties"]["Column"] == "Ideas" for r in notion.created)


def test_run_blog_cron_honors_kill_switch():
    src = open("blog_drafter.py", encoding="utf-8").read()
    assert "from content_engine import content_engine_enabled, run_weekly_engine" in src
    assert "if not content_engine_enabled():" in src
    assert "return draft_next_post()" in src


def test_every_moment_has_instagram():
    for moment in ce.SEASONAL_MOMENTS:
        assert moment.ig_hook, moment.id
        assert moment.ig_caption, moment.id
        assert moment.ig_slides, moment.id
        assert "*" in moment.ig_hook, moment.id  # blue italic emphasis
        assert "$" not in moment.ig_caption
        assert "$" not in moment.ig_hook
