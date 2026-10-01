"""Serve a just-published blog post before the next batched deploy.

blog_publisher commits the post to main via GitHub. Auto-deploy is off,
so that commit is not on the site until someone ships the pile. This
module writes the same entry to a JSON list kept in the database
(`app_state` key `state:blog_overlay`). get_all_posts() merges it, so
the running process can show the post within minutes.

After the next deploy, the same slug lives in blog_posts.py and the
overlay copy is ignored.

Fail-open on read: an unreadable overlay is an empty overlay and never
raises into a blog page request. A write that fails DOES raise, because
blog_publisher only flips the Notion card to "live" after it succeeds.

The overlay used to be `blog_overlay.json` beside the database on the
Render disk. That file is read once, only to carry an existing overlay
into the database (see `_legacy_overlay_path`); nothing writes it any
more.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Dict, List

OVERLAY_FILENAME = "blog_overlay.json"
OVERLAY_KEY = "state:blog_overlay"

_REQUIRED = ("slug", "title", "date", "content")


def _legacy_overlay_path() -> Path:
    """Where the overlay used to live. Read once to migrate, never written."""
    dbp = (os.environ.get("DATABASE_PATH") or "").strip()
    if dbp:
        return Path(dbp).resolve().parent / OVERLAY_FILENAME
    return Path(__file__).resolve().parent / "data" / OVERLAY_FILENAME


def _read_rows() -> List[Dict]:
    """The stored overlay rows. Raises if the database cannot be read, so a
    writer never builds on a list it could not see."""
    import app_state
    data = app_state.get_json(OVERLAY_KEY, None)
    if data is None:
        app_state.migrate_legacy_json_file(OVERLAY_KEY,
                                           str(_legacy_overlay_path()))
        data = app_state.get_json(OVERLAY_KEY, None)
    if not isinstance(data, list):
        return []
    return [row for row in data
            if isinstance(row, dict) and all(row.get(k) for k in _REQUIRED)]


def load_overlay() -> List[Dict]:
    try:
        return _read_rows()
    except Exception as e:  # noqa: BLE001 - never raise into a page request
        print(f"[blog_live] overlay read failed: {e}")
        return []


def save_overlay_entry(entry: Dict) -> Dict:
    """Upsert one post onto the overlay. Raises if it cannot be saved.
    Returns {'key', 'slug', 'count'}."""
    slug = (entry.get("slug") or "").strip()
    if not slug:
        raise ValueError("overlay entry needs a slug")
    for key in _REQUIRED:
        if not entry.get(key):
            raise ValueError(f"overlay entry missing {key}")
    stored = {
        "slug": slug,
        "title": entry["title"],
        "date": entry["date"],
        "meta_description": entry.get("meta_description") or "",
        "content": entry["content"],
    }
    import app_state
    rows = [r for r in _read_rows() if r.get("slug") != slug]
    rows.insert(0, stored)
    app_state.set_json(OVERLAY_KEY, rows)
    return {"key": OVERLAY_KEY, "slug": slug, "count": len(rows)}


def merge_overlay(posts: List[Dict]) -> List[Dict]:
    """Git copy wins when the slug already exists (post-deploy). Overlay
    fills in slugs the running process does not yet have."""
    by_slug = {}
    for post in posts:
        slug = (post.get("slug") or "").strip()
        if slug:
            by_slug[slug] = dict(post)
    for row in load_overlay():
        slug = (row.get("slug") or "").strip()
        if slug and slug not in by_slug:
            by_slug[slug] = dict(row)
    return list(by_slug.values())


def overlay_has_slug(slug: str) -> bool:
    want = (slug or "").strip()
    if not want:
        return False
    return any((r.get("slug") or "").strip() == want for r in load_overlay())
