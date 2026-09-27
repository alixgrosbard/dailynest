"""Passive rendering for the writer-owned Letter Ledger fact graph."""

from datetime import datetime, timedelta
from html import escape
import os
import re
from typing import Any, Dict
from urllib.parse import urlsplit
from importlib import import_module

from source_email_links import native_gmail_id

DUE_HORIZON_DAYS = 60
EMPTY_DIAGNOSTIC = "No display items in this window; source completeness unverified"
SAFE_LINK_SCHEMES = frozenset({"http", "https", "mailto"})


def _signed_email_url(base_url, user_id, gmail_id):
    """Use the production signer only when the live secret is configured."""
    if not os.environ.get("SECRET_KEY") or not user_id or not gmail_id:
        return ""
    signer = import_module("digest_sender").signed_email_url
    return signer(base_url, user_id, gmail_id)


def _fact_links(fact, base_url):
    links = []
    for link in fact.get("source_links") or []:
        url = str(link.get("url") or "").strip()
        kind = str(link.get("kind") or "").strip().casefold()
        owner = str(link.get("account_user_id") or "").strip()
        gmail_id = str(link.get("gmail_id") or "").strip()
        try:
            parsed_url = urlsplit(url)
        except ValueError:
            parsed_url = None
        hostname = (parsed_url.hostname.casefold()
                    if parsed_url and parsed_url.hostname else "")
        is_raw_gmail = hostname == "mail.google.com"
        is_gmail_lookalike = hostname.startswith("mail.google.com.")
        if is_gmail_lookalike:
            # A provider-looking URL on another host is never retained or
            # upgraded based on a stale envelope field.
            continue
        if kind == "gmail" or is_raw_gmail:
            # Never carry a provider URL into a customer-facing letter. A
            # Gmail envelope is linkable only when intake retained both the
            # direct message ID and the server-bound mailbox owner.
            if not (native_gmail_id(gmail_id) and owner):
                continue
            url = _signed_email_url(base_url, owner, gmail_id)
            if not url:
                continue
        try:
            scheme = urlsplit(url).scheme.casefold()
        except ValueError:
            continue
        if not url or scheme not in SAFE_LINK_SCHEMES:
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
    lines = []
    for field, value in (fact.get("fields") or {}).items():
        if value in (None, "", [], {}):
            continue
        label = re.sub(r"\s+", " ", str(field).replace("_", " ")).strip().capitalize()
        lines.append(f"{label}: {value}" if label else str(value))
    return lines


def _normal_text(value):
    return " ".join(str(value or "").casefold().split())


def _render_fact(html_parts, text_parts, fact, occurrence=None, *, nested=False,
                 deadline=False, base_url="https://dailynest.io"):
    title = str(fact.get("title") or "Untitled")
    details = []
    if occurrence:
        if nested and occurrence.get("date"):
            details.append(_pretty_date(occurrence.get("date")))
        details.extend(value for value in (
            _pretty_time(occurrence.get("time")), occurrence.get("location")) if value)
        if deadline and occurrence.get("date"):
            details.insert(0, f"Deadline: {_pretty_date(occurrence.get('date'))}")
    fields = _field_lines(fact)
    margin = "8px 0 0 18px" if nested else "12px 0"
    border = "padding-left:10px;border-left:2px solid #E8DDD4;" if nested else ""
    html_parts.append(f'<div style="margin:{margin};{border}">')
    html_parts.append(f'<div><strong>{escape(title)}</strong>')
    if fact.get("child"):
        html_parts.append(f' <span style="color:#6B625C">· {escape(str(fact["child"]))}</span>')
    html_parts.append('</div>')
    if details:
        html_parts.append(f'<div style="color:#554D48">{escape(" · ".join(details))}</div>')
    for line in fields:
        if _normal_text(line) != _normal_text(title):
            html_parts.append(f'<div style="color:#554D48">{escape(line)}</div>')
    links = _fact_links(fact, base_url)
    if links:
        html_parts.append(f'<div style="font-size:13px">{links}</div>')
    html_parts.append('</div>')
    text_values = [title]
    if fact.get("child"):
        text_values.append(str(fact["child"]))
    text_parts.append(("  " if nested else "") +
                      " · ".join(text_values + details + fields))


def _node_sort(node, occurrences, facts):
    occurrence = occurrences.get(node)
    fact = facts[(occurrence or {}).get("fact_id") or node[5:]]
    return ((occurrence or {}).get("date") or "9999-99-99",
            (occurrence or {}).get("time") or "99:99",
            fact.get("title") or "", node)


def render_journal_letter(graph: Dict[str, Any], as_of: str,
                          horizon_days: int = DUE_HORIZON_DAYS,
                          base_url: str = "https://dailynest.io"):
    """Render the approved graph without reading other stores or mutating it."""
    facts = {item["fact_id"]: dict(item) for item in graph.get("facts") or []}
    all_occurrences = [dict(item) for item in graph.get("occurrences") or []]
    relations = [dict(item) for item in graph.get("relationships") or []]
    horizon = (datetime.strptime(as_of, "%Y-%m-%d").date() +
               timedelta(days=horizon_days)).isoformat()
    visible_facts = {fact_id: fact for fact_id, fact in facts.items()
                     if fact.get("visibility") == "show"}

    dated = {}
    undated_occurrences = {}
    overdue_actions = {}
    all_occurrence_ids_by_fact = {}
    active_occurrences_by_fact = {}
    for occurrence in all_occurrences:
        fact_id = occurrence.get("fact_id")
        fact = visible_facts.get(fact_id)
        occurrence_id = occurrence.get("occurrence_id")
        if not fact or not occurrence_id:
            continue
        all_occurrence_ids_by_fact.setdefault(fact_id, []).append(occurrence_id)
        if occurrence.get("status") == "cancelled":
            continue
        active_occurrences_by_fact.setdefault(fact_id, []).append(occurrence)
        date = occurrence.get("date")
        if not date:
            undated_occurrences[occurrence_id] = occurrence
            continue
        if date < as_of:
            if fact.get("fact_type") == "action":
                overdue_actions.setdefault(fact_id, []).append(occurrence)
        elif date <= horizon:
            dated[occurrence_id] = occurrence

    parent = {}
    children = {}
    virtual_nodes = {}
    for relation in sorted(relations, key=lambda item: str(item.get("relationship_id") or "")):
        target = relation.get("to_occurrence_id")
        source_fact_id = relation.get("from_fact_id")
        if (target not in dated or source_fact_id not in visible_facts or
                (relation.get("to_fact_id") and
                 dated[target].get("fact_id") != relation.get("to_fact_id"))):
            continue
        source = relation.get("from_occurrence_id")
        if source:
            source_occurrence = dated.get(source) or undated_occurrences.get(source)
            if not source_occurrence or source_occurrence.get("fact_id") != source_fact_id:
                continue
        else:
            source_occurrences = active_occurrences_by_fact.get(source_fact_id, [])
            if len(source_occurrences) == 1:
                possible = source_occurrences[0]["occurrence_id"]
                if possible not in dated and possible not in undated_occurrences:
                    continue
                source = possible
            elif not all_occurrence_ids_by_fact.get(source_fact_id):
                source = f"fact:{source_fact_id}"
                virtual_nodes[source] = source_fact_id
            else:
                continue
        if source == target or source in parent:
            continue
        ancestor = target
        while ancestor in parent and ancestor != source:
            ancestor = parent[ancestor]
        if ancestor == source:
            continue
        parent[source] = target
        children.setdefault(target, []).append(source)

    html_parts = [
        '<!doctype html><html><body style="font-family:Arial,sans-serif;color:#302A27;'
        'background:#FDF8F3;max-width:680px;margin:auto;padding:24px">',
        '<h1 style="font-size:22px;margin:0 0 18px">Your family briefing</h1>',
    ]
    text_parts = ["Your family briefing"]
    emitted_virtual_facts = set()
    emitted_occurrences = set()
    render_occurrences = dict(dated)
    render_occurrences.update(undated_occurrences)

    def render_node(node, nested=False):
        occurrence = render_occurrences.get(node)
        fact_id = (occurrence or {}).get("fact_id") or virtual_nodes[node]
        _render_fact(html_parts, text_parts, visible_facts[fact_id], occurrence,
                     nested=nested, base_url=base_url)
        if not occurrence:
            emitted_virtual_facts.add(fact_id)
        else:
            emitted_occurrences.add(node)
        for child_node in sorted(children.get(node, []),
                                 key=lambda item: _node_sort(
                                     item, render_occurrences, visible_facts)):
            render_node(child_node, nested=True)

    roots = sorted((node for node in dated if node not in parent),
                   key=lambda item: _node_sort(item, dated, visible_facts))
    current_date = None
    for node in roots:
        date = dated[node]["date"]
        if date != current_date:
            current_date = date
            pretty = _pretty_date(date)
            html_parts.append(f'<h2 style="font-size:17px;margin-top:24px">{escape(pretty)}</h2>')
            text_parts.append(pretty)
        render_node(node)

    todos = []
    for fact_id, fact in visible_facts.items():
        if fact.get("fact_type") != "action" or fact_id in emitted_virtual_facts:
            continue
        if fact_id in overdue_actions:
            todos.extend((fact, occurrence) for occurrence in overdue_actions[fact_id])
        undated_for_fact = [item for item in undated_occurrences.values()
                            if item.get("fact_id") == fact_id and
                            item["occurrence_id"] not in emitted_occurrences]
        todos.extend((fact, occurrence) for occurrence in undated_for_fact)
        if not all_occurrence_ids_by_fact.get(fact_id):
            todos.append((fact, None))
    if todos:
        html_parts.append('<h2 style="font-size:17px;margin-top:24px">To-do</h2>')
        text_parts.append("To-do")
        for fact, occurrence in sorted(todos, key=lambda item: item[0].get("title") or ""):
            _render_fact(html_parts, text_parts, fact, occurrence,
                         deadline=occurrence is not None, base_url=base_url)

    undated = []
    for fact_id, fact in visible_facts.items():
        if fact.get("fact_type") == "action" or fact_id in emitted_virtual_facts:
            continue
        undated.extend((fact, occurrence) for occurrence in
                       undated_occurrences.values()
                       if occurrence.get("fact_id") == fact_id and
                       occurrence["occurrence_id"] not in emitted_occurrences)
        if not all_occurrence_ids_by_fact.get(fact_id):
            undated.append((fact, None))
    if undated:
        html_parts.append('<h2 style="font-size:17px;margin-top:24px">Worth noting</h2>')
        text_parts.append("Worth noting")
        for fact, occurrence in sorted(
                undated, key=lambda item: (item[0].get("title") or "",
                                           (item[1] or {}).get("time") or "")):
            _render_fact(html_parts, text_parts, fact, occurrence,
                         base_url=base_url)

    if len(text_parts) == 1:
        html_parts.append(f'<p data-shadow-status="incomplete">{EMPTY_DIAGNOSTIC}</p>')
        text_parts.append(EMPTY_DIAGNOSTIC)
    html_parts.append('</body></html>')
    return "".join(html_parts), "\n".join(text_parts)
