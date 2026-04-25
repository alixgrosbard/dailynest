"""
DailyNest blog drafter.

Picks the next Queued blog topic from the Notion pipeline, writes a draft
using Claude (with Luckie's voice doc + Maya's strategy doc as guardrails),
appends the draft to the Notion page, and flips the Status to
"Ready for Review".

Entry points:
    get_next_queued_post() -> Optional[dict]
    draft_blog_post(blog_page_id) -> dict

The Render cron job (cron_blog_drafter.py — added in Phase 3) wraps these.
"""

from datetime import datetime, timezone
from typing import Dict, Optional

import anthropic

from notion_api import NotionClient


# Notion page IDs (constants, not secrets — fine to have in code).
BLOG_PIPELINE_PARENT_ID = "34d4f2f99ec58123a56bee1ed30d2a10"
VOICE_DOC_ID = "34d4f2f99ec581f18d67ee51f4920145"
STRATEGY_DOC_ID = "34d4f2f99ec581aa97c2c103c6707f73"

# Same Opus 4.7 the briefing uses (matches BRIEFING_MODEL in briefing_generator.py).
# The Phase 2 spec named claude-opus-4-5-20250929, which doesn't exist as a public
# snapshot ID — using 4.7 to keep both Chief of Staff features on one model.
BLOG_DRAFTING_MODEL = "claude-opus-4-7"

# Status values per the spec. Comparison is case-insensitive and tolerates
# parenthetical context like "Blocked (pending Alix's decision)".
STATUS_QUEUED = "queued"
STATUS_DRAFTING = "drafting"
STATUS_READY = "ready for review"
STATUS_BLOCKED = "blocked"


def get_next_queued_post(notion: Optional[NotionClient] = None) -> Optional[Dict]:
    """
    Walk the blog pipeline parent in display order. Return the first child
    page whose Status starts with "Queued". Skips Blocked, Drafting, etc.
    Returns {'id': ..., 'title': ...} or None if nothing is ready to draft.
    """
    notion = notion or NotionClient()
    for child in notion.list_child_pages(BLOG_PIPELINE_PARENT_ID):
        status = (notion.get_page_property(child['id'], 'Status') or '').strip().lower()
        if status.startswith(STATUS_QUEUED):
            return child
    return None


def draft_blog_post(blog_page_id: str, notion: Optional[NotionClient] = None) -> Dict:
    """
    Generate a draft for the given blog page and write it back to Notion.

    Returns {'status': 'drafted'|'skipped'|'error', 'title': ..., 'detail': ...}.

    Side effects on the Notion page:
        - Appends "## Current Draft (YYYY-MM-DD)" + body
        - Sets Status to "Ready for Review"
        - Sets Draft assigned date to today (UTC date)
    """
    notion = notion or NotionClient()

    # Pull all the inputs we need: the topic guidance, plus voice + strategy docs.
    blog_guidance = notion.get_page_content(blog_page_id)
    voice_rules = notion.get_page_content(VOICE_DOC_ID)
    strategy = notion.get_page_content(STRATEGY_DOC_ID)
    title = _extract_title(blog_guidance)

    prompt = _build_prompt(title, blog_guidance, voice_rules, strategy)

    client = anthropic.Anthropic(timeout=300.0)
    response = client.messages.create(
        model=BLOG_DRAFTING_MODEL,
        max_tokens=4000,
        messages=[{"role": "user", "content": prompt}],
    )
    body = response.content[0].text.strip()

    today = datetime.now(timezone.utc).strftime('%Y-%m-%d')
    draft_section = f"\n---\n## Current Draft ({today})\n\n{body}\n"
    notion.update_page_content(blog_page_id, draft_section)

    notion.set_page_property(blog_page_id, 'Status', 'Ready for Review')
    notion.set_page_property(blog_page_id, 'Draft assigned date', today)

    return {
        'status': 'drafted',
        'title': title or '(untitled)',
        'detail': f'{len(body.split())} word draft written',
    }


# ============ INTERNALS ============


def _extract_title(blog_guidance: str) -> str:
    """Pull a usable title out of the page content (best-effort, optional)."""
    for line in blog_guidance.split('\n'):
        line = line.strip()
        if line.startswith('# '):
            return line[2:].strip()
    return ''


def _build_prompt(title: str, blog_guidance: str, voice_rules: str, strategy: str) -> str:
    """Assemble the drafting prompt sent to Claude."""
    return f"""You are drafting a blog post for DailyNest. Apply Luckie's voice rules strictly. Apply the screenshot test and the Page Six test before you finalize.

The strategy doc gives you context about the audience and the competitive landscape. The voice doc gives you the editorial rules. The page-specific guidance tells you what THIS piece needs to do. The voice rules are non-negotiable.

# Voice rules (non-negotiable)
{voice_rules}

# Strategic context
{strategy}

# This piece
Title: {title}

Strategic guidance for this piece:
{blog_guidance}

# Output format
Write the blog post body in markdown. Do NOT include the title at the top — the Notion page already has it. Use ## for section headings. Stay within the page's target word count. After the body, do not add commentary, meta notes, or self-evaluation. Output the post and only the post.
"""
