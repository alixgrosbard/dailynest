"""Links, paragraph breaks, and the draft section the publisher keeps."""
import ast
import os
from pathlib import Path

import pytest
from flask import Flask, request

import blog_publisher as bp
from notion_api import NotionClient
from tests.test_content_engine import FakeDB


PAGE = """## Strategic role
Secret planning note about getsense.ai that must never publish.
See [Sense pricing](https://getsense.ai/pricing) in the notes only.

## Current Draft (2026-07-01)
## Older headline
This older draft must not publish.

## Current Draft (2026-10-18)
## How to Stop ParentSquare Notifications (Mostly)
ParentSquare's Digest setting turns a day of school posts into one evening summary. Here's how to switch it on, and what it won't quiet.
The email announcing the app that would reduce email was the first of many.
Read the [parent FAQ](https://www.parentsquare.com/help?q=1&x=2) and our [pricing](https://dailynest.io/pricing).
A <b>bad</b> & "quote" [click](javascript:alert(1)) [data](data:text/html,hi) [script](JAVASCRIPT:alert(1)) [file](file:///etc/passwd).
- See [pricing](https://www.dailynest.io/blog/how-to-stop-parentsquare-notifications-mostly)
- Plain item
"""

FIRST = (
    "ParentSquare's Digest setting turns a day of school posts into one evening summary. "
    "Here's how to switch it on, and what it won't quiet."
)


def _entry():
    return bp.build_post_entry(
        "18. Your school switched to ParentSquare. Your inbox got louder.",
        PAGE,
        "2026-10-18",
    )


def test_links_are_kept_and_unsafe_schemes_are_dropped():
    content = _entry()["content"]
    assert '<a href="https://www.parentsquare.com/help?q=1&amp;x=2" rel="noopener noreferrer">parent FAQ</a>' in content
    assert "target=" not in content
    assert '<a href="/pricing">pricing</a>' in content
    assert '<a href="/blog/how-to-stop-parentsquare-notifications-mostly">' in content
    assert 'rel="noopener' not in content.split('href="/pricing"')[1].split('</a>')[0]
    assert "click" in content
    assert "javascript" not in content.lower()
    assert "data:text" not in content
    assert "file:" not in content
    assert "&lt;b&gt;bad&lt;/b&gt;" in content
    assert "&amp;" in content
    assert "&quot;quote&quot;" in content
    assert "getsense.ai" not in content


def test_paragraphs_stay_apart_and_meta_is_the_first_only():
    entry = _entry()
    paras = [p for p in entry["content"].split("<p>") if p]
    first = paras[0].split("</p>")[0]
    second = paras[1].split("</p>")[0]
    assert first == FIRST
    assert second.startswith("The email announcing")
    assert "The email" not in first
    assert entry["meta_description"] == FIRST
    assert "The email" not in entry["meta_description"]
    assert not entry["meta_description"].endswith("...")


def test_planning_notes_above_the_current_draft_never_publish():
    entry = _entry()
    blob = entry["title"] + entry["content"] + entry["meta_description"]
    assert "Secret planning" not in blob
    assert "Strategic role" not in blob
    assert "older draft must not publish" not in blob
    assert "Older headline" not in entry["title"]
    assert entry["title"] == "How to Stop ParentSquare Notifications (Mostly)"


def test_meta_trims_on_a_sentence_before_a_word():
    sentence = "This opening sentence is long enough to stand on its own."
    rest = " " + ("extra " * 30)
    page = (
        "## Current Draft (2026-10-18)\n"
        "## A long one\n"
        f"{sentence}{rest}\n"
        "The email announcing the app was the first of many.\n"
    )
    entry = bp.build_post_entry("A long one", page, "2026-10-18")
    assert entry["meta_description"] == sentence
    assert "extra" not in entry["meta_description"]
    assert "The email" not in entry["meta_description"]


def test_meta_trims_on_a_word_when_no_sentence_fits():
    line = " ".join(["alpha"] * 40)
    page = (
        "## Current Draft (2026-10-18)\n"
        "## No period yet\n"
        f"{line}\n"
        "The email should not leak into the description.\n"
    )
    entry = bp.build_post_entry("No period yet", page, "2026-10-18")
    assert entry["meta_description"].endswith("...")
    assert len(entry["meta_description"]) <= 158
    assert "The email" not in entry["meta_description"]
    assert "alpha" in entry["meta_description"]


def test_meta_does_not_split_on_a_price_decimal():
    line = "The price is $9.99 for the year and then " + ("more " * 40)
    page = (
        "## Current Draft (2026-10-18)\n"
        "## Price\n"
        f"{line}\n"
        "The email should not leak into the description.\n"
    )
    entry = bp.build_post_entry("Price", page, "2026-10-18")
    assert not entry["meta_description"].endswith("$9.")
    assert "$9.99" in entry["meta_description"]
    assert "The email" not in entry["meta_description"]


def test_external_lookalike_host_stays_external():
    html = bp._inline_md_to_html("[x](https://dailynest.io.evil.com/phish)")
    assert 'href="https://dailynest.io.evil.com/phish"' in html
    assert 'rel="noopener noreferrer"' in html
    assert "target=" not in html
    assert 'href="/phish"' not in html


def test_quote_in_the_address_cannot_break_the_tag():
    html = bp._inline_md_to_html('[x](https://evil.com/"onclick="alert(1))')
    assert html.startswith('<a href="')
    assert 'onclick="' not in html
    assert "&quot;onclick=&quot;" in html


def _rich(text, href=None, bold=False):
    return {
        "type": "text",
        "text": {"content": text, "link": {"url": href} if href else None},
        "annotations": {"bold": bold},
        "plain_text": text,
        "href": href,
    }


def _block(kind, parts):
    return {"type": kind, kind: {"rich_text": parts}}


def test_notion_rich_text_keeps_links_and_paragraph_gaps():
    client = NotionClient.__new__(NotionClient)
    blocks = [
        _block("heading_2", [_rich("Strategic role")]),
        _block("paragraph", [_rich("Secret planning note")]),
        _block("heading_2", [_rich("Current Draft (2026-10-18)")]),
        _block("heading_2", [_rich("How to Stop ParentSquare Notifications (Mostly)")]),
        _block("paragraph", [_rich(FIRST)]),
        _block("paragraph", [
            _rich("The email announcing the app. See the "),
            _rich("parent FAQ", href="https://www.parentsquare.com/help"),
            _rich("."),
        ]),
        _block("bulleted_list_item", [_rich("One")]),
        _block("bulleted_list_item", [_rich("Two", href="https://dailynest.io/pricing", bold=True)]),
    ]
    markdown = client._blocks_to_markdown(blocks)
    assert "Secret planning note\n\n## Current Draft" in markdown
    assert FIRST + "\n\nThe email" in markdown
    assert "- One\n- **[Two](https://dailynest.io/pricing)**" in markdown
    assert "\n\n- One" in markdown
    entry = bp.build_post_entry("18. ParentSquare", markdown, "2026-10-18")
    assert entry["meta_description"] == FIRST
    assert "Secret planning" not in entry["content"]
    assert '<a href="https://www.parentsquare.com/help" rel="noopener noreferrer">parent FAQ</a>' in entry["content"]
    assert '<strong><a href="/pricing">Two</a></strong>' in entry["content"]
    assert "<li>" in entry["content"]
    assert entry["content"].count("<ul>") == 1


def test_property_reader_stays_plain_text_but_markdown_keeps_links():
    from notion_api import PROPERTY_RE

    client = NotionClient.__new__(NotionClient)
    block = _block("paragraph", [
        _rich("Live URL:", bold=True),
        _rich(" https://dailynest.io/blog/example", href="https://dailynest.io/blog/example"),
    ])
    text = client._block_to_plain_text(block)
    m = PROPERTY_RE.match(text)
    assert m
    assert m.group(2).strip() == "https://dailynest.io/blog/example"
    assert "](" not in text
    assert "](https://dailynest.io/blog/example)" in client._blocks_to_markdown([block])


def test_parenthesis_urls():
    html = bp._inline_md_to_html("[x](javascript:alert(1))")
    assert html == "x"
    assert ")" not in html and "javascript" not in html and "<a" not in html
    wiki = bp._inline_md_to_html("[Wiki](https://en.wikipedia.org/wiki/Foo_(bar))")
    assert 'href="https://en.wikipedia.org/wiki/Foo_(bar)"' in wiki


def test_null_placeholder_in_source_is_inert():
    html = bp._inline_md_to_html("see \x00L0\x00 and [Real](https://example.com/a)")
    assert "\x00" not in html
    assert html.count("<a ") == 1
    assert ">Real</a>" in html
    bold = bp._inline_md_to_html("**[Two](https://example.com/b)**")
    assert bold.startswith("<strong><a ") and "*" not in bold


def test_meta_does_not_end_on_an_abbreviation():
    line = "Ask Mr. Smith about the schedule and the pickup line " + ("more " * 40)
    out = bp._trim_meta(line)
    assert not out.endswith("Mr.")
    assert out.endswith("...")
    line = "Talk to J. Smith about the schedule and the pickup line " + ("more " * 40)
    assert not bp._trim_meta(line).endswith("J.")


def test_short_first_sentence_can_end_the_description():
    text = "School email is overwhelming. " + ("word " * 60) + "end."
    assert bp._trim_meta(text) == "School email is overwhelming."


def test_notion_page_links_do_not_publish():
    for url in ("https://www.notion.so/Some-Page-abc", "https://app.notion.com/p/abc"):
        html = bp._inline_md_to_html(f"[notes]({url})")
        assert html == "notes"
        assert "href" not in html and "notion" not in html
    assert '<a href="https://example.com/x"' in bp._inline_md_to_html("[ok](https://example.com/x)")


GITHUB_FILE = '''BLOG_POSTS = [
    {
        "slug": "keep-me",
        "title": "Keep",
        "date": "2026-09-01",
        "meta_description": "keep",
        "content": """
<p>keep this post</p>
""",
    },
    {
        "slug": "how-to-stop-parentsquare-notifications-mostly",
        "title": "Old title",
        "date": "2026-10-18",
        "meta_description": "Old merged meta. The email...",
        "content": """
<p>Old merged paragraph.</p>
""",
    },
]
'''


class _Notion:
    def __init__(self, status="Published", live=None):
        self.writes = []
        self.status = status
        self.live = live or "https://dailynest.io/blog/how-to-stop-parentsquare-notifications-mostly"

    def get_database_row(self, page_id):
        return {
            "id": page_id,
            "title": "18. Your school switched to ParentSquare. Your inbox got louder.",
            "properties": {"Status": self.status, "Live URL": self.live},
        }

    def get_page_content(self, page_id):
        return PAGE

    def set_db_property(self, *args, **kwargs):
        raise AssertionError("republish must not write Notion")


def test_republish_dry_run_writes_nothing(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "dailynest.db"))
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)

    def boom(*args, **kwargs):
        raise AssertionError("dry run must not call GitHub")

    monkeypatch.setattr(bp, "_github_get_blog_posts_file", boom)
    monkeypatch.setattr(bp, "_github_put_blog_posts_file", boom)
    out = bp.republish_post("page-18", notion=_Notion(), db=FakeDB(), execute=False)
    assert out["status"] == "dry_run"
    assert out["execute"] is False
    assert out["slug"] == "how-to-stop-parentsquare-notifications-mostly"
    assert out["meta_description"] == FIRST
    assert "The email" not in out["meta_description"]
    assert "javascript" not in out["content"].lower()


def test_republish_execute_replaces_the_post_and_keeps_the_date(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "dailynest.db"))
    monkeypatch.setenv("GITHUB_TOKEN", "fake-token")
    saved = {}

    def fake_get():
        return GITHUB_FILE, "sha-1"

    def fake_put(content, sha, message):
        saved["content"] = content
        saved["sha"] = sha
        saved["message"] = message
        return {"commit_sha": "abc", "commit_url": "https://github.com/example"}

    monkeypatch.setattr(bp, "_github_get_blog_posts_file", fake_get)
    monkeypatch.setattr(bp, "_github_put_blog_posts_file", fake_put)
    db = FakeDB()
    out = bp.republish_post("page-18", notion=_Notion(), db=db, execute=True)
    assert out["status"] == "committed"
    assert out["date"] == "2026-10-18"
    assert saved["sha"] == "sha-1"
    text = saved["content"]
    assert text.count('"how-to-stop-parentsquare-notifications-mostly"') == 1
    assert '"keep-me"' in text
    assert "keep this post" in text
    assert "Old merged paragraph" not in text
    assert FIRST in text
    assert "The email announcing" in text
    assert 'rel="noopener noreferrer"' in text
    assert "target=" not in text
    assert "javascript" not in text.lower()
    assert db.events[0]["event_type"] == "republished"
    import blog_live
    assert blog_live.overlay_has_slug("how-to-stop-parentsquare-notifications-mostly")


def test_republish_refuses_a_post_that_is_not_already_published(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)

    def boom(*args, **kwargs):
        raise AssertionError("must not call GitHub")

    monkeypatch.setattr(bp, "_github_get_blog_posts_file", boom)
    monkeypatch.setattr(bp, "_github_put_blog_posts_file", boom)
    out = bp.republish_post("page-18", notion=_Notion(status="Approved"), db=FakeDB(), execute=True)
    assert out["status"] == "error"
    assert "Published" in out["error"]


def test_republish_missing_slug_writes_nothing(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "dailynest.db"))
    monkeypatch.setenv("GITHUB_TOKEN", "fake-token")
    puts = []
    monkeypatch.setattr(bp, "_github_get_blog_posts_file", lambda: ("BLOG_POSTS = [\n]\n", "sha"))
    monkeypatch.setattr(bp, "_github_put_blog_posts_file", lambda *a, **k: puts.append(a))
    out = bp.republish_post("page-18", notion=_Notion(), db=FakeDB(), execute=True)
    assert out["status"] == "error"
    assert "not in blog_posts.py" in out["error"]
    assert puts == []


def test_republish_route_is_key_gated_and_dry_by_default(monkeypatch):
    source = Path("web_server.py").read_text(encoding="utf-8")
    nodes = [n for n in ast.parse(source).body
             if isinstance(n, ast.FunctionDef) and n.name == "admin_blog_republish"]
    assert nodes, "republish route missing"
    app = Flask(__name__)
    app.config["TESTING"] = True
    namespace = {"app": app, "request": request, "os": os}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "web_server.py", "exec"), namespace)
    monkeypatch.setenv("ADMIN_KEY", "test-admin-secret")
    calls = []

    def fake(page_id, notion=None, db=None, execute=False):
        calls.append((page_id, execute))
        return {"status": "dry_run" if not execute else "committed"}

    monkeypatch.setattr(bp, "republish_post", fake)
    client = app.test_client()
    assert client.get("/admin/blog/republish?page_id=abc").status_code == 404
    dry = client.get("/admin/blog/republish?key=test-admin-secret&page_id=abc")
    assert dry.status_code == 200
    assert dry.json["status"] == "dry_run"
    real = client.get("/admin/blog/republish?key=test-admin-secret&page_id=abc&execute=1")
    assert real.status_code == 200
    assert calls == [("abc", False), ("abc", True)]
    missing = client.get("/admin/blog/republish?key=test-admin-secret")
    assert missing.status_code == 400
