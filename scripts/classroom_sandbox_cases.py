"""Synthetic, offline inputs and acceptance checks for classroom rehearsal."""
from __future__ import annotations

from copy import deepcopy
import re

from bs4 import BeautifulSoup


SYNTHETIC_EMAILS = [
    {"message_id": "maya-bridges-1", "sender": "Ms. Chen <chen@class.invalid>", "subject": "Willow class: building bridges", "date": "Mon, 14 Sep 2026 08:00:00 +0000", "body": "Maya tested bridge designs with blocks and explained why her strongest bridge worked."},
    {"message_id": "maya-writing-2", "sender": "Ms. Chen <chen@class.invalid>", "subject": "Willow class: Maya's writing", "date": "Mon, 14 Sep 2026 08:30:00 +0000", "body": "Maya drafted a story, revised the opening, and added details to make the sequence clear."},
    {"message_id": "leo-reading-3", "sender": "Ms. Chen <chen@class.invalid>", "subject": "Willow class: Leo reads aloud", "date": "Mon, 14 Sep 2026 09:00:00 +0000", "body": "Leo read a page from our class book aloud and used picture clues to explain a new word."},
    {"message_id": "logistics-4", "sender": "Willow School <office@school.invalid>", "subject": "Willow: forms, photos, dismissal, and attendance", "date": "Mon, 14 Sep 2026 10:00:00 +0000", "body": "Return the field-trip form by Friday if it is not already returned. Send two family photos if they are still needed. The dismissal plan is permanent; email Ms. Chen about later changes. Ask the office about attendance and the bus. Send medical questions to the nurse."},
    {"message_id": "gallery-5", "sender": "Willow School <office@school.invalid>", "subject": "Willow classroom photo gallery", "date": "Mon, 14 Sep 2026 10:30:00 +0000", "body": "The classroom photo gallery is available for families."},
    {"message_id": "welcome-6", "sender": "Willow School <office@school.invalid>", "subject": "Welcome to Willow", "date": "Mon, 14 Sep 2026 11:00:00 +0000", "body": "Welcome to the school community and family portal."},
    {"message_id": "weekend-7", "sender": "Willow School <office@school.invalid>", "subject": "Weekend enrichment", "date": "Mon, 14 Sep 2026 11:30:00 +0000", "body": "Optional weekend enrichment information for families."},
    {"message_id": "maya-bridges-1", "sender": "Ms. Chen <chen@class.invalid>", "subject": "Willow class: building bridges", "date": "Mon, 14 Sep 2026 08:00:00 +0000", "body": "Maya tested bridge designs with blocks and explained why her strongest bridge worked."},
]


def get_synthetic_emails():
    """Return independent copies so a rehearsal cannot mutate its fixtures."""
    return deepcopy(SYNTHETIC_EMAILS)


def _opening_text(html):
    soup = BeautifulSoup(html or "", "html.parser")
    nodes = soup.select('[data-dn-classroom-opening="1"]')
    return nodes, " ".join(node.get_text(" ", strip=True).lower() for node in nodes)


def _opening_boxes(html):
    soup = BeautifulSoup(html or "", "html.parser")
    boxes = []
    for node in soup.select('[data-dn-classroom-opening="1"]'):
        heading = node.find(["h1", "h2", "h3", "h4", "h5", "h6", "div"])
        heading_text = heading.get_text(" ", strip=True) if heading else ""
        match = re.search(r"from\s+(maya|leo)[’']s\s+classroom", heading_text, re.I)
        child = match.group(1).lower() if match else heading_text.lower()
        boxes.append((child, node.get_text(" ", strip=True).lower()))
    return boxes


def validate_result(parsed, first_html, second_html, receipt_count, decoded_ids):
    openings, opening_text = _opening_text(first_html)
    boxes = _opening_boxes(first_html)
    second_openings, _ = _opening_text(second_html)
    counts = {child: sum(1 for box_child, _ in boxes if box_child == child) for child in ("maya", "leo")}
    maya_box = " ".join(text for child, text in boxes if child == "maya")
    leo_box = " ".join(text for child, text in boxes if child == "leo")
    # One paragraph per kid, the newest kept (founder 2026-09-26, #508):
    # Maya's writing update (08:30) wins over her bridges update (08:00).
    learning_topics_present = (
        counts["maya"] == 1 and counts["leo"] == 1
        and ("writ" in maya_box or "wrote" in maya_box or "story" in maya_box)
        and "read" in leo_box
    )
    logistics_words = ("field-trip", "photo", "dismissal", "attendance", "bus", "nurse", "medical")
    no_logistics_inside_opening = not any(word in opening_text for word in logistics_words)
    practical_facts = ("field-trip form", "still needed", "permanent", "attendance", "bus", "nurse", "medical")
    full_text = BeautifulSoup(first_html or "", "html.parser").get_text(" ", strip=True).lower()
    practical_facts_preserved = all(fact in full_text for fact in practical_facts)
    photos_condition_preserved = ("two family photos" in full_text or "2 family photos" in full_text) and "still needed" in full_text
    later_changes_contact_preserved = "email" in full_text and "chen" in full_text and "later" in full_text and "change" in full_text
    filler_no_rows = not any(marker in full_text for marker in ("photo gallery", "welcome to willow", "weekend enrichment"))
    openings_rows = parsed.get("_classroom_openings", parsed.get("classroom_openings", []))
    normal_rows = parsed.get("events", []) + parsed.get("action_items", [])
    classroom_binding = bool(openings_rows) and all(item.get("source_email_id") and item.get("source_subject") and item.get("source_quote") for item in openings_rows)
    normal_binding = bool(normal_rows) and all(
        item.get("source_kind") == "email"
        and item.get("source_ref")
        and item.get("_source_binding_ref") == item.get("source_ref")
        and (item.get("source_email_id") or item.get("gmail_id"))
        and item.get("source_subject")
        and item.get("source_evidence", {}).get("identity")
        and item.get("_source_quote_proof") == "verified-source-quote"
        for item in normal_rows
    )
    source_binding_proven = classroom_binding and normal_binding
    form_rows = [item for item in normal_rows if "form" in str(item.get("task", item.get("source_evidence", {}).get("identity", ""))).lower()]
    form_deadline = any(item.get("deadline") == "2026-09-18" for item in form_rows)
    form_date = "friday" in full_text or bool(re.search(r"\bfri\.?\s*,?\s*sep\.?\s*18\b", full_text))
    form_condition_preserved = "field-trip form" in full_text and ("not already returned" in full_text or "not already submitted" in full_text) and form_date and form_deadline
    return {
        "one_grouped_opening_per_kid": counts["maya"] == 1 and counts["leo"] == 1 and len(openings) == 2,
        "learning_topics_present": learning_topics_present,
        "no_logistics_inside_opening": no_logistics_inside_opening,
        "practical_facts_preserved": practical_facts_preserved,
        "form_condition_preserved": form_condition_preserved,
        "photos_condition_preserved": photos_condition_preserved,
        "later_changes_contact_preserved": later_changes_contact_preserved,
        "filler_no_rows": filler_no_rows,
        "second_opening_omitted": not second_openings,
        "receipts_present": receipt_count >= 3,
        "source_binding_proven": source_binding_proven,
        "no_duplicate_input_rows": len(decoded_ids) == len(set(decoded_ids)),
    }
