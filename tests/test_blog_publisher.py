"""Blog publisher — parse a Notion draft into blog_posts.py, then commit.

The weekly content engine now drags "Publish this" straight into this
module. A bad parse, a missed HTML escape, or a broken insert into
BLOG_POSTS = [ would commit a broken file to main. These tests pin the
pure helpers and the refuse-to-publish gates. GitHub / Notion are mocked.
"""
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

import blog_publisher as bp


DRAFT = """# Notes

## Current Draft (2026-08-19)

## A parent-readable title

First paragraph with **bold** and a [link](https://dailynest.io).

## A section

- one item
- two item

<script>alert(1)</script>
"""

REDRAFT = """## Current Draft (2026-08-01)

## Old title

Old body that must not win.

## Current Draft (2026-08-19)

## New title

New body that must win.
"""


class FakeNotion:
    def __init__(self, status='Approved', markdown=DRAFT,
                 title='12. A parent-readable title'):
        self.status = status
        self.markdown = markdown
        self.title = title
        self.sets = []

    def get_database_row(self, page_id):
        return {'title': self.title, 'properties': {'Status': self.status}}

    def get_page_content(self, page_id):
        return self.markdown

    def set_db_property(self, page_id, prop, value, kind):
        self.sets.append((page_id, prop, value, kind))


def test_latest_draft_wins_on_a_redraft():
    title, body = bp._extract_latest_draft(REDRAFT)
    assert title == 'New title'
    assert 'must win' in body
    assert 'must not win' not in body


def test_missing_draft_section_is_none():
    assert bp._extract_latest_draft('# Just notes') is None


def test_row_title_fills_in_when_draft_has_no_heading():
    page = "## Current Draft (2026-08-19)\n\nJust a paragraph, no headline.\n"
    entry = bp.build_post_entry('12. Fallback title', page, '2026-08-22')
    assert entry['title'] == 'Fallback title'
    assert entry['slug'] == 'fallback-title'


def test_empty_draft_raises():
    # A heading with no body still extracts, then build_post_entry refuses.
    page = "## Current Draft (2026-08-19)\n\n## A title\n"
    with pytest.raises(ValueError, match='empty'):
        bp.build_post_entry('A title', page, '2026-08-22')


def test_page_without_draft_section_raises():
    with pytest.raises(ValueError, match='Current Draft'):
        bp.build_post_entry('A title', '# Just notes', '2026-08-22')


def test_build_post_entry_escapes_and_keeps_structure():
    entry = bp.build_post_entry('ignored', DRAFT, '2026-08-22')
    assert entry['slug'] == 'a-parent-readable-title'
    assert entry['title'] == 'A parent-readable title'
    assert entry['date'] == '2026-08-22'
    html = entry['content']
    assert '<strong>bold</strong>' in html
    assert '<a href="https://dailynest.io">link</a>' in html
    assert '<h2>A section</h2>' in html
    assert '<li>one item</li>' in html
    assert '<script>' not in html
    assert '&lt;script&gt;alert(1)&lt;/script&gt;' in html
    assert entry['meta_description'].startswith('First paragraph')


def test_meta_description_caps_and_skips_headings():
    long_para = 'word ' * 80
    page = f"## Current Draft (2026-08-19)\n\n## T\n\n{long_para}\n"
    meta = bp.build_post_entry('T', page, '2026-08-22')['meta_description']
    assert len(meta) <= 158
    assert meta.endswith('...')


def test_slugify_strips_punctuation_and_caps():
    assert bp._slugify("Don't Miss Picture Day") == 'dont-miss-picture-day'
    assert bp._slugify('A' * 90).count('-') == 0
    assert len(bp._slugify('A' * 90)) <= 70


def test_insert_entry_lands_at_the_top_of_the_list():
    source = 'BLOG_POSTS = [\n    {"slug": "older"},\n]\n'
    out = bp._insert_entry(source, '    {"slug": "newer"},\n')
    assert out.index('"newer"') < out.index('"older"')
    assert out.startswith('BLOG_POSTS = [\n    {"slug": "newer"}')


def test_insert_entry_refuses_a_moved_anchor():
    with pytest.raises(ValueError, match='BLOG_POSTS'):
        bp._insert_entry('POSTS = []\n', 'x')


def test_entry_source_uses_json_when_content_has_triple_quotes():
    src = bp._entry_source({
        'slug': 'x', 'title': 'X', 'date': '2026-08-22',
        'meta_description': 'm', 'content': 'say """hi"""',
    })
    assert '"""' not in src.split('"content":', 1)[1][:20]
    assert '\\"' in src or '"say' in src


def test_cooldown_blocks_until_three_days(temp_db):
    assert bp.check_cooldown(temp_db)['ok'] is True

    with temp_db._connection() as conn:
        conn.execute(
            "INSERT INTO draft_events "
            "(blog_page_id, blog_title, event_type, event_date) "
            "VALUES ('p1', 'T', 'published', ?)",
            (datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S'),),
        )
    cool = bp.check_cooldown(temp_db)
    assert cool['ok'] is False
    assert cool['days_remaining'] == bp.MIN_DAYS_BETWEEN_PUBLISHES


def test_cooldown_clears_after_three_days(temp_db):
    old = (datetime.now(timezone.utc) - timedelta(days=10)).strftime('%Y-%m-%d')
    with temp_db._connection() as conn:
        conn.execute(
            "INSERT INTO draft_events "
            "(blog_page_id, blog_title, event_type, event_date) "
            "VALUES ('p2', 'Older', 'published', ?)",
            (old,),
        )
    assert bp.check_cooldown(temp_db)['ok'] is True


def test_preview_refuses_a_row_that_is_not_approved(temp_db):
    notion = FakeNotion(status='Ready for Review')
    out = bp.preview_publish('page-1', notion=notion, db=temp_db)
    assert out['is_approved'] is False
    assert 'entry' not in out
    assert 'Approved' in out['error']


def test_publish_refuses_unapproved_and_does_not_touch_github(
        temp_db, monkeypatch):
    notion = FakeNotion(status='Draft')
    monkeypatch.setattr(
        bp, '_github_get_blog_posts_file',
        lambda: (_ for _ in ()).throw(AssertionError('github')))
    out = bp.publish_post('page-1', notion=notion, db=temp_db)
    assert out['status'] == 'error'
    assert 'Approved' in out['error']


def test_publish_honors_cooldown_unless_forced(temp_db, monkeypatch):
    with temp_db._connection() as conn:
        conn.execute(
            "INSERT INTO draft_events "
            "(blog_page_id, blog_title, event_type, event_date) "
            "VALUES ('p1', 'T', 'published', ?)",
            (datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S'),),
        )
    notion = FakeNotion()
    monkeypatch.setattr(
        bp, '_github_get_blog_posts_file',
        lambda: (_ for _ in ()).throw(AssertionError('github')))
    out = bp.publish_post('page-1', notion=notion, db=temp_db)
    assert out['status'] == 'cooldown'
    assert out['cooldown']['days_remaining'] >= 1


def test_publish_refuses_a_slug_already_on_main(temp_db, monkeypatch):
    notion = FakeNotion()
    existing = 'BLOG_POSTS = [\n    {"slug": "a-parent-readable-title"},\n]\n'
    monkeypatch.setattr(
        bp, '_github_get_blog_posts_file',
        lambda: (existing, 'sha1'))
    put = MagicMock()
    monkeypatch.setattr(bp, '_github_put_blog_posts_file', put)
    out = bp.publish_post('page-1', notion=notion, db=temp_db, force=True)
    assert out['status'] == 'error'
    assert 'already exists' in out['error']
    put.assert_not_called()


def test_publish_commits_then_flips_notion_and_logs(temp_db, monkeypatch):
    notion = FakeNotion()
    existing = 'BLOG_POSTS = [\n    {"slug": "older-post"},\n]\n'
    monkeypatch.setattr(
        bp, '_github_get_blog_posts_file',
        lambda: (existing, 'sha1'))
    put = MagicMock(return_value={
        'commit_sha': 'abc123', 'commit_url': 'https://github.com/x',
    })
    monkeypatch.setattr(bp, '_github_put_blog_posts_file', put)

    out = bp.publish_post('page-1', notion=notion, db=temp_db)
    assert out['status'] == 'published'
    assert out['slug'] == 'a-parent-readable-title'
    assert out['commit_sha'] == 'abc123'
    put.assert_called_once()
    new_source = put.call_args[0][0]
    assert '"slug": "a-parent-readable-title"' in new_source
    assert new_source.index('a-parent-readable-title') < new_source.index(
        'older-post')
    assert ('page-1', 'Status', 'Published', 'select') in notion.sets
    with temp_db._connection() as conn:
        n = conn.execute(
            "SELECT COUNT(*) FROM draft_events WHERE event_type='published' "
            "AND blog_page_id='page-1'"
        ).fetchone()[0]
    assert n == 1
