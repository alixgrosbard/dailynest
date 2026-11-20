"""
Thin Notion API wrapper for the DailyNest Chief of Staff content pipeline.

Named notion_api.py (not notion_client.py) because the official pip package
imports as `notion_client` — using the same name would create an import loop.

Public surface:
    NotionClient(api_key=None)
        .get_page_content(page_id) -> str           # markdown body
        .list_child_pages(parent_page_id) -> list   # [{id, title}, ...]
        .update_page_content(page_id, new_content)  # appends markdown as blocks
        .query_database_pages(database_id) -> list  # [{id, url, title, properties}, ...]
        .get_database_row(page_id) -> dict          # {id, url, title, properties} for one row
        .set_db_property(page_id, name, value, type) # update typed db property
        .create_database_page(database_id, properties, markdown='')  # new row + optional body
        .get_page_property(page_id, name) -> str    # legacy: "**Name:** value" body parse
        .set_page_property(page_id, name, value)    # legacy: rewrites the matching block

The blog pipeline uses a Notion database (data source 308dc15b-bb54-...)
where Status, Layer, etc. are typed properties. The legacy body-text
property pattern is still supported for any page that uses it.
"""

import os
import re
from typing import Dict, List, Optional

from notion_client import Client


HEADING_RE = re.compile(r'^(#{1,3})\s+(.*)$')
BULLET_RE = re.compile(r'^[-*]\s+(.*)$')
NUMBERED_RE = re.compile(r'^\d+\.\s+(.*)$')
QUOTE_RE = re.compile(r'^>\s?(.*)$')
DIVIDER_RE = re.compile(r'^---+$')

# Match "**Property Name:** value" possibly inside a bullet
PROPERTY_RE = re.compile(r'^\s*[-*]?\s*\*\*([^*:]+?):\*\*\s*(.*?)\s*$')


class NotionClient:
    """Wrapper around notion_client.Client with markdown helpers."""

    def __init__(self, api_key: Optional[str] = None):
        self.api_key = api_key or os.environ.get('NOTION_API_KEY')
        if not self.api_key:
            raise RuntimeError(
                "NOTION_API_KEY not set. Add it to env vars on Render "
                "(both web service AND cron services) and re-run."
            )
        self._client = Client(auth=self.api_key)

    # ============ READING ============

    def get_page_content(self, page_id: str) -> str:
        """Return the page body rendered as plain markdown."""
        blocks = self._fetch_all_blocks(page_id)
        return self._blocks_to_markdown(blocks)

    def list_child_pages(self, parent_page_id: str) -> List[Dict]:
        """
        Return [{'id': ..., 'title': ...}, ...] for every child page block
        directly under the given parent. Order matches Notion's display order.
        """
        out = []
        for block in self._fetch_all_blocks(parent_page_id):
            if block.get('type') == 'child_page':
                out.append({
                    'id': block['id'],
                    'title': block['child_page'].get('title', ''),
                })
        return out

    def get_page_property(self, page_id: str, property_name: str) -> Optional[str]:
        """
        Find a "**property_name:** value" line anywhere in the page body and
        return the value. Property names are case-insensitive. Returns None
        if not found.
        """
        return self.get_page_properties(page_id, [property_name]).get(property_name)

    def get_page_properties(self, page_id: str, names: List[str]) -> Dict[str, Optional[str]]:
        """
        Batch-friendly variant: fetch the page once, return a {name: value}
        dict for all requested property names. Returns None for any name
        that isn't found. Saves N-1 API calls when you need several props
        from the same page (used by the admin dashboard pipeline view).
        """
        targets = {n.strip().lower(): n for n in names}
        out: Dict[str, Optional[str]] = {n: None for n in names}
        for block in self._fetch_all_blocks(page_id):
            text = self._block_to_plain_text(block)
            if not text:
                continue
            for line in text.split('\n'):
                m = PROPERTY_RE.match(line)
                if not m:
                    continue
                key = m.group(1).strip().lower()
                if key in targets and out[targets[key]] is None:
                    out[targets[key]] = m.group(2).strip()
        return out

    # ============ WRITING ============

    def update_page_content(self, page_id: str, new_content: str) -> None:
        """
        Append `new_content` (markdown string) to the end of the page as
        Notion blocks. Existing content is left untouched. Use this to add
        a draft or any new section to a page.
        """
        new_blocks = self._markdown_to_blocks(new_content)
        if not new_blocks:
            return
        # Notion API caps block-children appends at 100 per call.
        for i in range(0, len(new_blocks), 100):
            chunk = new_blocks[i:i + 100]
            self._client.blocks.children.append(block_id=page_id, children=chunk)

    # ============ DATABASE OPERATIONS ============

    def query_database_pages(self, database_id: str) -> List[Dict]:
        """
        Query every row in a Notion database. Returns a list of
        {'id', 'url', 'title', 'properties'} dicts where 'properties' is a
        flattened {name: value} map. Pagination handled internally.
        """
        out: List[Dict] = []
        cursor = None
        while True:
            kwargs = {'database_id': database_id, 'page_size': 100}
            if cursor:
                kwargs['start_cursor'] = cursor
            resp = self._client.databases.query(**kwargs)
            for page in resp.get('results', []):
                out.append(self._parse_database_row(page))
            if not resp.get('has_more'):
                break
            cursor = resp.get('next_cursor')
        return out

    def get_database_row(self, page_id: str) -> Dict:
        """Fetch and flatten a single database row by page id."""
        page = self._client.pages.retrieve(page_id=page_id)
        return self._parse_database_row(page)

    def _parse_database_row(self, page: Dict) -> Dict:
        """Flatten a Notion database row into {id, url, title, properties}."""
        props = page.get('properties', {}) or {}
        flat: Dict[str, Optional[str]] = {}
        title = ''
        for name, prop in props.items():
            ptype = prop.get('type')
            if ptype == 'title':
                title_text = ''.join(t.get('plain_text', '') for t in prop.get('title', []))
                flat[name] = title_text
                if not title:
                    title = title_text
            elif ptype == 'rich_text':
                flat[name] = ''.join(t.get('plain_text', '') for t in prop.get('rich_text', []))
            elif ptype == 'select':
                sel = prop.get('select')
                flat[name] = sel.get('name') if sel else None
            elif ptype == 'multi_select':
                opts = prop.get('multi_select', []) or []
                flat[name] = ', '.join(o.get('name', '') for o in opts) or None
            elif ptype == 'date':
                d = prop.get('date')
                flat[name] = d.get('start') if d else None
            elif ptype == 'url':
                flat[name] = prop.get('url')
            elif ptype == 'checkbox':
                flat[name] = prop.get('checkbox')
            elif ptype == 'number':
                flat[name] = prop.get('number')
            elif ptype == 'status':
                s = prop.get('status')
                flat[name] = s.get('name') if s else None
            else:
                flat[name] = None
        return {
            'id': page['id'],
            'url': page.get('url', ''),
            'title': title,
            'properties': flat,
            'created_time': page.get('created_time') or '',
            'last_edited_time': page.get('last_edited_time') or '',
        }

    def set_db_property(self, page_id: str, property_name: str, value, prop_type: str = 'select') -> None:
        """
        Update a single typed property on a database row.
        Supported prop_type values: 'select', 'date', 'rich_text', 'url',
        'status', 'checkbox'.
        """
        self._client.pages.update(
            page_id=page_id,
            properties=self._typed_property(property_name, value, prop_type))

    def set_db_properties(self, page_id: str, updates: Dict) -> None:
        """Update several typed properties on one row in a single call.

        `updates` is {name: (prop_type, value)}. One request, so a row is
        never left half-moved (Column changed, Status not) by a failure
        between two calls.
        """
        payload = {}
        for name, (prop_type, value) in (updates or {}).items():
            payload.update(self._typed_property(name, value, prop_type))
        if payload:
            self._client.pages.update(page_id=page_id, properties=payload)

    @staticmethod
    def _typed_property(property_name: str, value, prop_type: str) -> Dict:
        if prop_type == 'checkbox':
            return {property_name: {'checkbox': bool(value)}}
        if prop_type == 'select':
            payload = {property_name: {'select': {'name': value} if value else None}}
        elif prop_type == 'status':
            payload = {property_name: {'status': {'name': value} if value else None}}
        elif prop_type == 'date':
            payload = {property_name: {'date': {'start': value} if value else None}}
        elif prop_type == 'rich_text':
            payload = {property_name: {
                'rich_text': [{'type': 'text', 'text': {'content': str(value)}}] if value else []
            }}
        elif prop_type == 'url':
            payload = {property_name: {'url': value or None}}
        else:
            raise ValueError(f"Unsupported prop_type: {prop_type}")
        return payload

    def create_database_page(self, database_id: str, properties: Dict,
                             markdown: str = "") -> Dict:
        """
        Create a row in a Notion database. `properties` is a flat
        {name: python value} map (same names the dashboard already uses).
        Optional `markdown` becomes the page body. Returns the same
        {id, url, title, properties} shape as query_database_pages.
        """
        payload = self._properties_to_notion(properties)
        children = self._markdown_to_blocks(markdown) if markdown else []
        # Notion caps children at 100 per create call; extra blocks append after.
        first, rest = children[:100], children[100:]
        kwargs = {
            "parent": {"database_id": database_id},
            "properties": payload,
        }
        if first:
            kwargs["children"] = first
        page = self._client.pages.create(**kwargs)
        parsed = self._parse_database_row(page)
        for i in range(0, len(rest), 100):
            self._client.blocks.children.append(
                block_id=parsed["id"], children=rest[i:i + 100],
            )
        return parsed

    @staticmethod
    def _chunk_rich_text(value: str, limit: int = 2000) -> List[Dict]:
        text = str(value or "")
        if not text:
            return []
        out = []
        for i in range(0, len(text), limit):
            chunk = text[i:i + limit]
            out.append({"type": "text", "text": {"content": chunk}})
        return out

    def _properties_to_notion(self, properties: Dict) -> Dict:
        """Map a flat {name: value} dict onto Notion property payloads."""
        title_keys = {"title", "name"}
        select_keys = {"status", "layer", "priority", "lane", "effort", "column"}
        url_keys = {"live url", "url"}
        date_keys = {"target publish date", "draft assigned date", "date surfaced"}
        payload = {}
        for name, value in (properties or {}).items():
            key = name.strip()
            lowered = key.lower()
            if lowered in title_keys or lowered == "title":
                chunks = self._chunk_rich_text(value)
                # Title properties use the same rich-text objects.
                payload[key] = {"title": chunks or [{"type": "text", "text": {"content": ""}}]}
            elif lowered in select_keys:
                payload[key] = {"select": {"name": value} if value else None}
            elif lowered in url_keys:
                payload[key] = {"url": value or None}
            elif lowered in date_keys:
                payload[key] = {"date": {"start": value} if value else None}
            else:
                payload[key] = {"rich_text": self._chunk_rich_text(value)}
        return payload

    # ============ LEGACY: BODY-TEXT PROPERTY PARSE ============

    def set_page_property(self, page_id: str, property_name: str, value: str) -> bool:
        """
        Find the existing "**property_name:** value" block and rewrite its
        value while preserving the bullet/bold formatting. Returns True if
        the property was found and updated, False if it didn't exist (caller
        can decide whether to append a new property line).
        """
        target = property_name.strip().lower()
        for block in self._fetch_all_blocks(page_id):
            block_type = block.get('type')
            plain = self._block_to_plain_text(block)
            m = PROPERTY_RE.match(plain)
            if m and m.group(1).strip().lower() == target:
                # Rebuild the rich_text: bold "Name:" + space + plain value
                new_rt = [
                    self._make_rich_text(f"{m.group(1)}: ", bold=True),
                    self._make_rich_text(value),
                ]
                self._client.blocks.update(
                    block_id=block['id'],
                    **{block_type: {'rich_text': new_rt}},
                )
                return True
        return False

    # ============ INTERNALS ============

    def _fetch_all_blocks(self, block_id: str) -> List[Dict]:
        """Walk the cursor and return every direct child block of `block_id`."""
        out = []
        cursor = None
        while True:
            resp = self._client.blocks.children.list(
                block_id=block_id,
                start_cursor=cursor,
                page_size=100,
            )
            out.extend(resp.get('results', []))
            if not resp.get('has_more'):
                break
            cursor = resp.get('next_cursor')
        return out

    def _block_to_plain_text(self, block: Dict, with_links: bool = False) -> str:
        """
        Render a block's rich_text back to markdown-flavored text so callers
        that parse for **bold** prefixes (e.g. PROPERTY_RE) keep working.
        Notion's API delivers bold via annotations, not literal asterisks.
        """
        block_type = block.get('type')
        if not block_type:
            return ''
        payload = block.get(block_type, {})
        if not isinstance(payload, dict):
            return ''
        rt = payload.get('rich_text', [])
        parts = []
        for part in rt:
            text = part.get('plain_text', '')
            if not text:
                continue
            href = ''
            if with_links:
                href = part.get('href') or ''
                if not href:
                    link = (part.get('text') or {}).get('link') or {}
                    if isinstance(link, dict):
                        href = link.get('url') or ''
            if href:
                label = text.replace('[', '').replace(']', '')
                safe_href = href.replace(')', '%29').replace(' ', '%20').replace('\n', '').replace('\r', '')
                text = f'[{label}]({safe_href})'
            if part.get('annotations', {}).get('bold'):
                text = f'**{text}**'
            parts.append(text)
        return ''.join(parts)

    def _blocks_to_markdown(self, blocks: List[Dict]) -> str:
        """Render a list of blocks back to markdown.

        Each paragraph is its own block, so paragraphs are separated by a
        blank line. Consecutive list items stay together, or the publisher
        would turn one list into many single-item lists.
        """
        lines = []
        prev_type = None
        list_types = {'bulleted_list_item', 'numbered_list_item'}
        for block in blocks:
            block_type = block.get('type', '')
            text = self._block_to_plain_text(block, with_links=True)
            if block_type == 'heading_1':
                line = f"# {text}"
            elif block_type == 'heading_2':
                line = f"## {text}"
            elif block_type == 'heading_3':
                line = f"### {text}"
            elif block_type == 'bulleted_list_item':
                line = f"- {text}"
            elif block_type == 'numbered_list_item':
                line = f"1. {text}"
            elif block_type == 'quote':
                line = f"> {text}"
            elif block_type == 'divider':
                line = '---'
            elif block_type == 'code':
                payload = block.get('code', {})
                lang = payload.get('language', '')
                line = f"```{lang}\n{text}\n```"
            elif block_type == 'child_page':
                line = f"[child page] {block.get('child_page', {}).get('title', '')}"
            elif block_type == 'paragraph':
                if not text:
                    prev_type = block_type
                    continue
                line = text
            else:
                if not text:
                    continue
                line = text
            same_list = block_type in list_types and prev_type == block_type
            if lines and not same_list:
                lines.append('')
            lines.append(line)
            prev_type = block_type
        return '\n'.join(lines)

    def _markdown_to_blocks(self, markdown: str) -> List[Dict]:
        """
        Parse markdown into Notion block payloads suitable for blocks.children.append.
        Supports: headings 1-3, bulleted/numbered lists, quotes, dividers, paragraphs.
        Inline bold (**text**) is preserved; other inline formatting is dropped.
        """
        blocks = []
        for raw_line in markdown.split('\n'):
            line = raw_line.rstrip()
            if not line.strip():
                continue

            m = HEADING_RE.match(line)
            if m:
                level = len(m.group(1))
                blocks.append(self._heading_block(level, m.group(2)))
                continue

            if DIVIDER_RE.match(line):
                blocks.append({'object': 'block', 'type': 'divider', 'divider': {}})
                continue

            m = BULLET_RE.match(line)
            if m:
                blocks.append(self._list_block('bulleted_list_item', m.group(1)))
                continue

            m = NUMBERED_RE.match(line)
            if m:
                blocks.append(self._list_block('numbered_list_item', m.group(1)))
                continue

            m = QUOTE_RE.match(line)
            if m:
                blocks.append({
                    'object': 'block', 'type': 'quote',
                    'quote': {'rich_text': self._inline_to_rich_text(m.group(1))},
                })
                continue

            blocks.append({
                'object': 'block', 'type': 'paragraph',
                'paragraph': {'rich_text': self._inline_to_rich_text(line)},
            })
        return blocks

    def _heading_block(self, level: int, text: str) -> Dict:
        block_type = f'heading_{min(level, 3)}'
        return {
            'object': 'block', 'type': block_type,
            block_type: {'rich_text': self._inline_to_rich_text(text)},
        }

    def _list_block(self, block_type: str, text: str) -> Dict:
        return {
            'object': 'block', 'type': block_type,
            block_type: {'rich_text': self._inline_to_rich_text(text)},
        }

    def _inline_to_rich_text(self, text: str) -> List[Dict]:
        """
        Tokenize inline **bold** spans. Keeps the rich_text minimal but
        correct enough for property labels and emphasis in body copy.
        """
        if '**' not in text:
            return [self._make_rich_text(text)]

        out: List[Dict] = []
        cursor = 0
        bold_open = False
        for m in re.finditer(r'\*\*', text):
            chunk = text[cursor:m.start()]
            if chunk:
                out.append(self._make_rich_text(chunk, bold=bold_open))
            cursor = m.end()
            bold_open = not bold_open
        tail = text[cursor:]
        if tail:
            out.append(self._make_rich_text(tail, bold=bold_open))
        return out or [self._make_rich_text(text)]

    @staticmethod
    def _make_rich_text(text: str, bold: bool = False) -> Dict:
        return {
            'type': 'text',
            'text': {'content': text, 'link': None},
            'annotations': {
                'bold': bold, 'italic': False, 'strikethrough': False,
                'underline': False, 'code': False, 'color': 'default',
            },
            'plain_text': text,
            'href': None,
        }
