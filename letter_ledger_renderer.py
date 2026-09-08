"""Passive HTML rendering for writer-approved Ledger facts."""

from datetime import datetime, timedelta
from html import escape
from typing import Any, Dict


DUE_HORIZON_DAYS = 60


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


def _field_lines(fact):
    return [str(value) for value in (fact.get("fields") or {}).values()
            if value not in (None, "", [], {})]


def _normal_text(value):
    return " ".join(str(value or "").casefold().split())


def _render_fact(html_parts, text_parts, fact, occurrence=None, *, nested=False):
    title = str(fact.get("title") or "Untitled")
    child = fact.get("child")
    details = []
    if occurrence:
        details = [value for value in (
            _pretty_time(occurrence.get("time")), occurrence.get("location")) if value]
    fields = _field_lines(fact)
    margin = "8px 0 0 18px" if nested else "12px 0"
    border = "padding-left:10px;border-left:2px solid #E8DDD4;" if nested else ""
    html_parts.append(f'<div style="margin:{margin};{border}">')
    html_parts.append(f'<div><strong>{escape(title)}</strong>')
    if child:
        html_parts.append(f' <span style="color:#6B625C">· {escape(str(child))}</span>')
    html_parts.append('</div>')
    if details:
        html_parts.append(f'<div style="color:#554D48">{escape(" · ".join(details))}</div>')
    for line in fields:
        if _normal_text(line) != _normal_text(title):
            html_parts.append(f'<div style="color:#554D48">{escape(line)}</div>')
    links = _fact_links(fact)
    if links:
        html_parts.append(f'<div style="font-size:13px">{links}</div>')
    html_parts.append('</div>')
    text_parts.append(("  " if nested else "") + " · ".join([title] + details + fields))


def render_journal_letter(graph: Dict[str, Any], as_of: str,
                          horizon_days: int = DUE_HORIZON_DAYS):
    """Render each approved display item once without reading or mutating state."""
    facts = {item["fact_id"]: dict(item) for item in graph.get("facts") or []}
    occurrences = [dict(item) for item in graph.get("occurrences") or []]
    relations = [dict(item) for item in graph.get("relationships") or []]
    as_of_date = datetime.strptime(as_of, "%Y-%m-%d").date()
    horizon = (as_of_date + timedelta(days=horizon_days)).isoformat()

    candidates = []
    for occurrence in occurrences:
        fact = facts.get(occurrence.get("fact_id"))
        date = occurrence.get("date")
        if (not fact or fact.get("visibility") != "show" or
                occurrence.get("status") == "cancelled"):
            continue
        if date and (date < as_of or date > horizon):
            continue
        candidates.append(occurrence)

    visible_occurrence_ids = {item["occurrence_id"] for item in candidates}
    all_occurrence_fact_ids = {item.get("fact_id") for item in occurrences}
    occurrences_by_fact = {}
    for occurrence in candidates:
        occurrences_by_fact.setdefault(occurrence["fact_id"], []).append(occurrence)
    nested_by_target = {}
    suppressed_occurrences = set()
    suppressed_facts = set()
    for relation in relations:
        target = relation.get("to_occurrence_id")
        source_fact = facts.get(relation.get("from_fact_id"))
        if (not target or target not in visible_occurrence_ids or not source_fact or
                source_fact.get("visibility") != "show"):
            continue
        nested_by_target.setdefault(target, []).append(source_fact)
        source_occurrence = relation.get("from_occurrence_id")
        if source_occurrence:
            suppressed_occurrences.add(source_occurrence)
        elif len(occurrences_by_fact.get(source_fact["fact_id"], [])) <= 1:
            suppressed_facts.add(source_fact["fact_id"])

    visible_occurrences = [
        item for item in candidates
        if item["occurrence_id"] not in suppressed_occurrences
        and item["fact_id"] not in suppressed_facts
        and facts[item["fact_id"]].get("fact_type") != "action"
    ]
    visible_occurrences.sort(key=lambda item: (
        item.get("date") or "9999-99-99", item.get("time") or "99:99",
        facts[item["fact_id"]].get("title") or ""))

    html_parts = [
        '<!doctype html><html><body style="font-family:Arial,sans-serif;color:#302A27;'
        'background:#FDF8F3;max-width:680px;margin:auto;padding:24px">',
        '<h1 style="font-size:22px;margin:0 0 18px">Your family briefing</h1>',
    ]
    text_parts = ["Your family briefing"]
    visible_facts = [fact for fact in facts.values()
                     if fact.get("visibility") == "show"]
    if not visible_facts:
        message = "This shadow needs source review before it can be graded."
        html_parts.append(f'<p data-shadow-status="incomplete">{message}</p></body></html>')
        text_parts.append(message)
        return "".join(html_parts), "\n\n".join(text_parts)

    emitted_facts = set()
    current_date = None
    for occurrence in visible_occurrences:
        fact = facts[occurrence["fact_id"]]
        date = occurrence.get("date") or "Undated"
        if date != current_date:
            current_date = date
            html_parts.append(f'<h2 style="font-size:17px;margin-top:24px">{escape(_pretty_date(date))}</h2>')
            text_parts.append(_pretty_date(date))
        _render_fact(html_parts, text_parts, fact, occurrence)
        emitted_facts.add(fact["fact_id"])
        for nested in nested_by_target.get(occurrence["occurrence_id"], []):
            _render_fact(html_parts, text_parts, nested, nested=True)
            emitted_facts.add(nested["fact_id"])

    todos = [fact for fact in visible_facts
             if fact.get("fact_type") == "action"
             and fact["fact_id"] not in emitted_facts]
    if todos:
        html_parts.append('<h2 style="font-size:17px;margin-top:24px">To-do</h2>')
        text_parts.append("To-do")
        for fact in sorted(todos, key=lambda item: item.get("title") or ""):
            occurrence = next(iter(occurrences_by_fact.get(fact["fact_id"], [])), None)
            _render_fact(html_parts, text_parts, fact, occurrence)
            emitted_facts.add(fact["fact_id"])

    undated = [fact for fact in visible_facts
               if fact["fact_id"] not in emitted_facts
               and fact["fact_id"] not in all_occurrence_fact_ids]
    if undated:
        html_parts.append('<h2 style="font-size:17px;margin-top:24px">Worth noting</h2>')
        text_parts.append("Worth noting")
        for fact in sorted(undated, key=lambda item: item.get("title") or ""):
            _render_fact(html_parts, text_parts, fact)
            emitted_facts.add(fact["fact_id"])

    html_parts.append('</body></html>')
    return "".join(html_parts), "\n".join(text_parts)
