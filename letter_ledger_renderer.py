"""Passive HTML rendering for writer-approved Ledger facts."""

from datetime import datetime
from html import escape
from typing import Any, Dict


def _fact_links(fact):
    links = []
    for link in fact.get("source_links") or []:
        url = str(link.get("url") or "").strip()
        if not url:
            continue
        label = escape(str(link.get("label") or "Source"))
        links.append(f'<a href="{escape(url, quote=True)}">{label}</a>')
    return " · ".join(links)


def _pretty_date(value):
    try:
        return datetime.strptime(value, "%Y-%m-%d").strftime("%A, %B %-d")
    except (TypeError, ValueError):
        return str(value or "")


def _pretty_time(value):
    try:
        return datetime.strptime(value, "%H:%M").strftime("%-I:%M %p")
    except (TypeError, ValueError):
        return str(value or "")


def render_journal_letter(graph: Dict[str, Any], as_of: str):
    """Return HTML and plain text without reading or mutating any store."""
    facts = {item["fact_id"]: dict(item) for item in graph.get("facts") or []}
    occurrences = [dict(item) for item in graph.get("occurrences") or []]
    relations = [dict(item) for item in graph.get("relationships") or []]
    nested_fact_ids = {item["from_fact_id"] for item in relations}
    nested_by_occurrence = {}
    for relation in relations:
        occurrence_id = relation.get("to_occurrence_id")
        if occurrence_id:
            nested_by_occurrence.setdefault(occurrence_id, []).append(
                relation["from_fact_id"])

    visible_occurrences = []
    for occurrence in occurrences:
        fact = facts.get(occurrence.get("fact_id"))
        if not fact or fact.get("visibility") != "show":
            continue
        if fact["fact_id"] in nested_fact_ids:
            continue
        if occurrence.get("date") and occurrence["date"] < as_of:
            continue
        visible_occurrences.append(occurrence)
    visible_occurrences.sort(key=lambda item: (
        item.get("date") or "9999-99-99", item.get("time") or "99:99",
        facts[item["fact_id"]].get("title") or ""))

    html_parts = [
        '<!doctype html><html><body style="font-family:Arial,sans-serif;color:#222;max-width:680px;margin:auto">',
        '<h1 style="font-size:22px">Your family briefing</h1>',
    ]
    text_parts = ["Your family briefing"]
    if not visible_occurrences and not any(
            fact.get("visibility") == "show" and fact.get("fact_type") == "action"
            and fact_id not in nested_fact_ids for fact_id, fact in facts.items()):
        empty = "No upcoming kid information is confirmed yet."
        html_parts.append(f"<p>{empty}</p></body></html>")
        text_parts.append(empty)
        return "".join(html_parts), "\n\n".join(text_parts)

    current_date = None
    for occurrence in visible_occurrences:
        fact = facts[occurrence["fact_id"]]
        date = occurrence.get("date") or "Undated"
        if date != current_date:
            current_date = date
            html_parts.append(f'<h2 style="font-size:17px;margin-top:24px">{escape(_pretty_date(date))}</h2>')
            text_parts.append(_pretty_date(date))
        details = [value for value in (
            _pretty_time(occurrence.get("time")), occurrence.get("location")) if value]
        child = fact.get("child")
        title = fact.get("title") or "Untitled"
        html_parts.append('<div style="margin:12px 0">')
        html_parts.append(f'<div><strong>{escape(title)}</strong>')
        if child:
            html_parts.append(f' <span style="color:#666">· {escape(str(child))}</span>')
        html_parts.append('</div>')
        if details:
            html_parts.append(f'<div style="color:#555">{escape(" · ".join(details))}</div>')
        links = _fact_links(fact)
        if links:
            html_parts.append(f'<div style="font-size:13px">{links}</div>')
        text_parts.append(" · ".join([title] + details))
        for nested_id in nested_by_occurrence.get(occurrence["occurrence_id"], []):
            nested = facts.get(nested_id)
            if not nested or nested.get("visibility") != "show":
                continue
            nested_links = _fact_links(nested)
            html_parts.append('<div style="margin:8px 0 0 18px;padding-left:10px;border-left:2px solid #ddd">')
            html_parts.append(escape(nested.get("title") or ""))
            if nested_links:
                html_parts.append(f'<div style="font-size:13px">{nested_links}</div>')
            html_parts.append('</div>')
            text_parts.append(f"  {nested.get('title') or ''}")
        html_parts.append('</div>')

    todos = [fact for fact_id, fact in facts.items()
             if fact.get("visibility") == "show"
             and fact.get("fact_type") == "action"
             and fact_id not in nested_fact_ids]
    if todos:
        html_parts.append('<h2 style="font-size:17px;margin-top:24px">To-do</h2><ul>')
        text_parts.append("To-do")
        for fact in sorted(todos, key=lambda item: item.get("title") or ""):
            links = _fact_links(fact)
            html_parts.append(f'<li style="margin:8px 0">{escape(fact.get("title") or "")}')
            if links:
                html_parts.append(f' <span style="font-size:13px">{links}</span>')
            html_parts.append('</li>')
            text_parts.append(f"• {fact.get('title') or ''}")
        html_parts.append('</ul>')
    html_parts.append('</body></html>')
    return "".join(html_parts), "\n".join(text_parts)
