"""Drag Publish this, it goes live — overlay, flag, token, dry run."""
import json
import os
from datetime import date

import pytest

import app_state
import blog_live
import blog_publisher as bp
import content_engine as ce
from blog_posts import get_all_posts, get_post_by_slug

from tests.test_content_engine import FakeDB, FakeNotion, row


MILO_MD = """
## Strategic role
Capture.

## Current Draft (2026-07-14)
## Milo shut down
Avni Patel Thompson posted the note on Substack. Eighteen months in.

## The ambition was the bug
An assistant that does everything has a thousand ways to be wrong.

One email. The school ones. In the morning. With coffee.
"""

BTS_MD = """
## Current Draft (Aug 4, 2026, reordered per Alix)
**Working headline:** *The Best Back-to-School Apps*

### DailyNest ([dailynest.io](http://dailynest.io)) — $[X]/month
Reads the inbox.

**CTA (placeholder, confirm before publish):** Try DailyNest free for [X] days.
*[Verify before publish: DailyNest's actual price.]*
"""


def test_overlay_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "dailynest.db"))
    entry = {
        "slug": "milo-shut-down",
        "title": "Milo shut down",
        "date": "2026-08-25",
        "meta_description": "Avni posted the note.",
        "content": "<p>Avni posted the note.</p>",
    }
    saved = blog_live.save_overlay_entry(entry)
    assert saved["slug"] == "milo-shut-down"
    assert saved["key"] == "state:blog_overlay"
    assert saved["count"] == 1
    assert len(app_state.get_json("state:blog_overlay")) == 1
    assert not (tmp_path / "blog_overlay.json").exists()
    loaded = blog_live.load_overlay()
    assert loaded[0]["title"] == "Milo shut down"
    merged = blog_live.merge_overlay([{"slug": "what-dailynest-is", "title": "What DailyNest is", "date": "2026-08-23", "content": "<p>x</p>"}])
    slugs = {p["slug"] for p in merged}
    assert "milo-shut-down" in slugs
    assert "what-dailynest-is" in slugs


def test_overlay_does_not_override_git_copy(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "dailynest.db"))
    blog_live.save_overlay_entry({
        "slug": "what-dailynest-is",
        "title": "STALE overlay title",
        "date": "2099-01-01",
        "content": "<p>stale</p>",
    })
    git = [{"slug": "what-dailynest-is", "title": "What DailyNest is", "date": "2026-08-23", "content": "<p>git</p>"}]
    merged = blog_live.merge_overlay(git)
    assert len(merged) == 1
    assert merged[0]["title"] == "What DailyNest is"


def test_get_all_posts_copies_and_merges(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "dailynest.db"))
    blog_live.save_overlay_entry({
        "slug": "brand-new-overlay-only",
        "title": "Overlay only",
        "date": "2026-08-25",
        "content": "<p>hi</p>",
        "meta_description": "hi",
    })
    posts = get_all_posts()
    assert any(p["slug"] == "brand-new-overlay-only" for p in posts)
    found = get_post_by_slug("brand-new-overlay-only")
    assert found["title"] == "Overlay only"
    # request-handler stamps must not leak onto the module list
    posts[0]["preview"] = "mutated"
    again = get_all_posts()
    assert "preview" not in again[0]


def test_build_post_entry_milo():
    entry = bp.build_post_entry(
        "16. Milo shut down. The school emails kept coming.",
        MILO_MD, "2026-08-25",
    )
    assert entry["slug"] == "milo-shut-down"
    assert "ambition was the bug" in entry["content"].lower()
    assert bp._placeholder_warnings(entry) == []


def test_build_post_entry_flags_placeholders():
    entry = bp.build_post_entry(
        "21. Best Back-to-School Apps for Parents in 2026, Reviewed Honestly (Including Ours)",
        BTS_MD, "2026-08-25",
    )
    hits = bp._placeholder_warnings(entry)
    assert "price_placeholder" in hits
    assert "draft_notes_in_body" in hits


def test_flag_off_by_default(monkeypatch):
    monkeypatch.delenv("BLOG_PUBLISH_NOW_ENABLED", raising=False)
    assert bp.publish_now_enabled() is False
    monkeypatch.setenv("BLOG_PUBLISH_NOW_ENABLED", "1")
    assert bp.publish_now_enabled() is True
    monkeypatch.setenv("BLOG_PUBLISH_NOW_ENABLED", "off")
    assert bp.publish_now_enabled() is False


def test_flag_registered():
    src = open("web_server.py", encoding="utf-8").read()
    assert "('BLOG_PUBLISH_NOW_ENABLED', 'bool', None)" in src
    assert "/admin/blog/publish-now" in src


def test_waiting_cards_noop_when_flag_off(monkeypatch):
    monkeypatch.delenv("BLOG_PUBLISH_NOW_ENABLED", raising=False)
    published = []
    out = bp.publish_waiting_board_cards(
        notion=FakeNotion(blog=[
            row("16. Milo shut down", "Approved", id="milo", column="Publish this"),
        ]),
        db=FakeDB(),
        publisher=lambda *a, **k: published.append(a) or {"status": "published"},
    )
    assert out["status"] == "skipped"
    assert out["reason"] == "flag_off"
    assert published == []


def test_waiting_cards_publish_when_flag_on(monkeypatch):
    monkeypatch.setenv("BLOG_PUBLISH_NOW_ENABLED", "1")
    monkeypatch.setenv("GITHUB_TOKEN", "fake-token")
    published = []
    notion = FakeNotion(blog=[
        row("16. Milo shut down", "Approved", id="milo", column="Publish this"),
    ])
    out = bp.publish_waiting_board_cards(
        notion=notion,
        db=FakeDB(),
        publisher=lambda page_id, notion=None, db=None, force=False: (
            published.append({"page_id": page_id, "force": force})
            or {"status": "published", "title": "Milo shut down"}
        ),
    )
    assert published == [{"page_id": "milo", "force": True}]
    assert out["status"] == "published"
    assert out["page_id"] == "milo"


def test_waiting_cards_skips_placeholder(monkeypatch):
    monkeypatch.setenv("BLOG_PUBLISH_NOW_ENABLED", "1")
    monkeypatch.setenv("GITHUB_TOKEN", "fake-token")
    published = []
    bp.publish_waiting_board_cards(
        notion=FakeNotion(blog=[
            row("Drop a card here", "Queued", id="drop", column="Publish this"),
        ]),
        db=FakeDB(),
        publisher=lambda *a, **k: published.append(a) or {"status": "published"},
    )
    assert published == []


def test_missing_token_does_not_call_github(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setenv("BLOG_PUBLISH_NOW_ENABLED", "1")
    alerts = []
    out = bp.publish_waiting_board_cards(
        notion=FakeNotion(blog=[
            row("16. Milo", "Approved", id="milo", column="Publish this"),
        ]),
        db=FakeDB(),
        alerter=lambda s, b: (alerts.append((s, b)) or {'durable': True}),
        publisher=lambda *a, **k: {"status": "published"},
    )
    assert out["github_token_set"] is False
    assert "GITHUB_TOKEN" in out["error"]
    assert alerts


def test_missing_token_with_empty_board_does_not_invent_pending_post(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setenv("BLOG_PUBLISH_NOW_ENABLED", "1")
    monkeypatch.setattr(bp, '_last_token_alert_at', 0)
    alerts = []
    published = []
    out = bp.publish_waiting_board_cards(
        notion=FakeNotion(blog=[]), db=FakeDB(),
        alerter=lambda s, b: (alerts.append((s, b)) or {'durable': True}),
        publisher=lambda *a, **k: published.append((a, k)))
    assert out == {'status': 'idle'}
    assert alerts == []
    assert published == []


def test_missing_token_with_only_scheduled_post_does_not_alert(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setenv("BLOG_PUBLISH_NOW_ENABLED", "1")
    monkeypatch.setattr(bp, '_last_token_alert_at', 0)
    alerts = []
    out = bp.publish_waiting_board_cards(
        notion=FakeNotion(blog=[
            row("Scheduled", "Approved", id="scheduled",
                column="Publish on schedule")]), db=FakeDB(),
        alerter=lambda s, b: (alerts.append((s, b)) or {'durable': True}))
    assert out == {'status': 'idle'}
    assert alerts == []


def test_schedule_column_is_not_publish_now():
    pile = [
        row("16. Milo shut down", "Approved", id="milo",
            column="Publish on schedule"),
    ]
    assert ce.board_publish_rows(pile) == []
    assert ce.board_schedule_rows(pile)[0]["id"] == "milo"


def test_process_blog_board_does_not_publish_schedule_column():
    published = []
    ce.process_blog_board(
        notion=FakeNotion(blog=[
            row("16. Milo shut down", "Approved", id="milo",
                column="Publish on schedule"),
        ]),
        db=FakeDB(),
        publisher=lambda *a, **k: published.append(a) or {"status": "published"},
        drafter=lambda *a, **k: {"status": "drafted"},
        mailer=lambda p: None,
        alerter=lambda s, b: None,
        moments=(),
    )
    assert published == []


def test_midweek_nudge_for_schedule_column(monkeypatch):
    sent = []

    def fake_send(titles, url):
        sent.append((titles, url))

    monkeypatch.setattr("notifications.send_schedule_nudge_email", fake_send)
    out = ce.maybe_midweek_nudge(
        notion=FakeNotion(blog=[
            row("16. Milo shut down", "Approved", id="milo",
                column="Publish on schedule"),
        ]),
        db=FakeDB(),
        today=date(2026, 8, 25),
        mailer=lambda p: None,
    )
    assert out["action"] == "schedule_nudge"
    assert sent
    assert "Milo" in sent[0][0][0]


def test_preview_publish_writes_nothing(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "dailynest.db"))
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setattr(bp, "check_cooldown", lambda db: {
        "ok": True, "days_since_last": None, "days_remaining": 0, "last_published": None,
    })

    class Notion:
        def get_database_row(self, page_id):
            return {
                "id": page_id,
                "title": "16. Milo shut down. The school emails kept coming.",
                "properties": {"Status": "Approved"},
            }

        def get_page_content(self, page_id):
            return MILO_MD

        def set_db_property(self, *a, **k):
            raise AssertionError("dry run must not write Notion")

    out = bp.preview_publish("milo", notion=Notion(), db=FakeDB())
    assert out["is_approved"] is True
    assert out["entry"]["slug"] == "milo-shut-down"
    assert out["github_token_set"] is False
    assert app_state.get("state:blog_overlay") is None
    assert out["placeholders"] == []


def test_publish_post_missing_token_writes_nothing(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "dailynest.db"))
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setattr(bp, "check_cooldown", lambda db: {
        "ok": True, "days_since_last": None, "days_remaining": 0, "last_published": None,
    })

    class Notion:
        def get_database_row(self, page_id):
            return {
                "id": page_id,
                "title": "16. Milo shut down. The school emails kept coming.",
                "properties": {"Status": "Approved"},
            }

        def get_page_content(self, page_id):
            return MILO_MD

        def set_db_property(self, *a, **k):
            raise AssertionError("must not write Notion without a token")

    out = bp.publish_post("milo", notion=Notion(), db=FakeDB(), force=True)
    assert out["status"] == "error"
    assert out["github_token_set"] is False
    assert app_state.get("state:blog_overlay") is None


def test_publish_post_overlay_then_notion(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "dailynest.db"))
    monkeypatch.setenv("GITHUB_TOKEN", "fake-token")
    monkeypatch.setattr(bp, "check_cooldown", lambda db: {
        "ok": True, "days_since_last": None, "days_remaining": 0, "last_published": None,
    })
    wrote = []
    mailed = []

    class Notion:
        def get_database_row(self, page_id):
            return {
                "id": page_id,
                "title": "16. Milo shut down. The school emails kept coming.",
                "properties": {"Status": "Approved", "Column": "Publish this"},
            }

        def get_page_content(self, page_id):
            return MILO_MD

        def set_db_property(self, page_id, name, value, ptype):
            wrote.append((name, value))

    monkeypatch.setattr(bp, "_github_get_blog_posts_file",
                        lambda: ("BLOG_POSTS = [\n]\n", "sha"))
    monkeypatch.setattr(bp, "_github_put_blog_posts_file",
                        lambda content, sha, message: {
                            "commit_sha": "abc123",
                            "commit_url": "https://github.com/example",
                        })
    monkeypatch.setattr("notifications.send_post_live_email",
                        lambda title, url: mailed.append((title, url)))

    out = bp.publish_post("milo", notion=Notion(), db=FakeDB(), force=True)
    assert out["status"] == "published"
    assert out["live_url"] == "https://dailynest.io/blog/milo-shut-down"
    assert ("Status", "Published") in wrote
    assert ("Column", "Live") in wrote
    assert ("Live URL", "https://dailynest.io/blog/milo-shut-down") in wrote
    assert blog_live.overlay_has_slug("milo-shut-down")
    assert mailed == []
    assert get_post_by_slug("milo-shut-down")["title"] == "Milo shut down"


def test_overlay_failure_does_not_flip_notion(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "dailynest.db"))
    monkeypatch.setenv("GITHUB_TOKEN", "fake-token")
    monkeypatch.setattr(bp, "check_cooldown", lambda db: {
        "ok": True, "days_since_last": None, "days_remaining": 0, "last_published": None,
    })
    wrote = []

    class Notion:
        def get_database_row(self, page_id):
            return {
                "id": page_id,
                "title": "16. Milo shut down. The school emails kept coming.",
                "properties": {"Status": "Approved"},
            }

        def get_page_content(self, page_id):
            return MILO_MD

        def set_db_property(self, *a, **k):
            wrote.append(a)

    monkeypatch.setattr(bp, "_github_get_blog_posts_file",
                        lambda: ("BLOG_POSTS = [\n]\n", "sha"))
    monkeypatch.setattr(bp, "_github_put_blog_posts_file",
                        lambda *a, **k: {"commit_sha": "abc", "commit_url": "u"})
    monkeypatch.setattr("blog_live.save_overlay_entry",
                        lambda entry: (_ for _ in ()).throw(OSError("disk full")))

    out = bp.publish_post("milo", notion=Notion(), db=FakeDB(), force=True)
    assert out["status"] == "committed_not_live"
    assert out["live_url"] is None
    assert wrote == []


def _overlay_row(slug="milo-shut-down"):
    return {"slug": slug, "title": "Milo shut down", "date": "2026-08-25",
            "meta_description": "", "content": "<p>x</p>"}


def test_legacy_overlay_file_is_carried_across_once_then_ignored(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "dailynest.db"))
    legacy = tmp_path / "blog_overlay.json"
    legacy.write_text(json.dumps([_overlay_row("old-post")]))
    assert [r["slug"] for r in blog_live.load_overlay()] == ["old-post"]
    assert json.loads(app_state.get("state:blog_overlay"))[0]["slug"] == "old-post"
    # The file is never written again, and once carried it is never re-read.
    legacy.write_text(json.dumps([_overlay_row("changed-on-disk")]))
    blog_live.save_overlay_entry(_overlay_row("new-post"))
    slugs = [r["slug"] for r in blog_live.load_overlay()]
    assert slugs == ["new-post", "old-post"]
    assert json.loads(legacy.read_text())[0]["slug"] == "changed-on-disk"


def test_load_overlay_is_empty_when_the_database_raises(monkeypatch, capsys):
    def boom(*a, **k):
        raise RuntimeError("database is locked")
    monkeypatch.setattr(app_state, "get_json", boom)
    assert blog_live.load_overlay() == []
    assert blog_live.overlay_has_slug("anything") is False
    assert blog_live.merge_overlay([{"slug": "a", "title": "t"}])[0]["slug"] == "a"
    assert "overlay read failed" in capsys.readouterr().out


def test_save_overlay_entry_raises_when_the_write_fails(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "dailynest.db"))
    blog_live.save_overlay_entry(_overlay_row("kept"))

    def boom(*a, **k):
        raise RuntimeError("database is locked")
    monkeypatch.setattr(app_state, "set_json", boom)
    with pytest.raises(RuntimeError):
        blog_live.save_overlay_entry(_overlay_row("lost"))
    monkeypatch.undo()
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "dailynest.db"))
    assert [r["slug"] for r in blog_live.load_overlay()] == ["kept"]


def test_save_overlay_entry_does_not_build_on_an_unreadable_list(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "dailynest.db"))
    blog_live.save_overlay_entry(_overlay_row("kept"))

    def boom(*a, **k):
        raise RuntimeError("database is locked")
    monkeypatch.setattr(app_state, "get_json", boom)
    with pytest.raises(RuntimeError):
        blog_live.save_overlay_entry(_overlay_row("second"))
