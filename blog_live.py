"""Serve a just-published blog post before the next batched deploy.

blog_publisher commits the post to main via GitHub. Auto-deploy is off,
so that commit is not on the site until someone ships the pile. This
module writes the same entry to a JSON overlay on the persistent disk
(`/var/data/blog_overlay.json` in prod). get_all_posts() merges it, so
the running process can show the post within minutes.

After the next deploy, the same slug lives in blog_posts.py and the
overlay copy is ignored.

Fail-open: a missing or unreadable file is an empty overlay. Never
raises into a blog page request.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Dict, List, Optional

OVERLAY_FILENAME = "blog_overlay.json"

_REQUIRED = ("slug", "title", "date", "content")


def overlay_path() -> Path:
    dbp = (os.environ.get("DATABASE_PATH") or "").strip()
    if dbp:
        return Path(dbp).resolve().parent / OVERLAY_FILENAME
    return Path(__file__).resolve().parent / "data" / OVERLAY_FILENAME


def load_overlay() -> List[Dict]:
    path = overlay_path()
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    except OSError as e:
        print(f"[blog_live] overlay read failed: {e}")
        return []
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        print(f"[blog_live] overlay JSON broken: {e}")
        return []
    if not isinstance(data, list):
        return []
    out = []
    for row in data:
        if isinstance(row, dict) and all(row.get(k) for k in _REQUIRED):
            out.append(row)
    return out


def save_overlay_entry(entry: Dict) -> Dict:
    """Upsert one post onto the overlay. Atomic replace. Returns the path."""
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
    rows = [r for r in load_overlay() if r.get("slug") != slug]
    rows.insert(0, stored)
    path = overlay_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    os.replace(tmp, path)
    return {"path": str(path), "slug": slug, "count": len(rows)}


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
