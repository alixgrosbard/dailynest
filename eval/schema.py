"""Data shapes for the digest eval harness.

These mirror what an A+ digest *contains* (see DIGEST_REDESIGN_PLAN section 1) at a
structure level, deliberately decoupled from any production class so the harness
stays import-free of the live pipeline. When Step 1.5 lands a structured-export
seam in main.py, that exporter should emit these same shapes.

A digest is a set of SECTIONS, each holding ITEMS. The canonical sections, in
priority order, are:

    today, this_week, coming_up, ongoing, set_aside

``set_aside`` is the recoverable footer: items the system chose to hide/trim. An
expected item that lands there still counts as *present* (not a silent drop) as
long as it is marked recoverable.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from typing import Optional


SECTION_ORDER = ["today", "this_week", "coming_up", "ongoing", "set_aside"]

# Affordances an A+ row may expose. Used by the scorer to check that actionable
# items actually give the parent a way to act.
KNOWN_AFFORDANCES = {"calendar", "edit", "dismiss", "assign", "mark_done", "see_email", "add"}

FAMILY = "Family"
# No kid pill: a household/parent-level item (tuition, gala, parent social) or a
# genuinely-can't-tell item — the title carries it (founder rule 2026-06-18, which
# retires "Family" as the catch-all). An item that OMITS "kid" still defaults to
# FAMILY for backward compatibility; only an EXPLICIT null/"" means no pill.
NO_PILL = ""


@dataclass
class Email:
    """One (anonymized) input email. Documentation/forward-compat only: the
    golden->golden scorer does NOT parse these. They exist so a case records the
    real input shape, and so a future real-pipeline run can be fed the same bytes."""

    id: str
    sender: str = ""
    subject: str = ""
    date: str = ""          # RFC-2822 or ISO; free-form, not parsed here
    body: str = ""

    @staticmethod
    def from_dict(d: dict) -> "Email":
        return Email(
            id=str(d.get("id", "")),
            sender=d.get("sender", ""),
            subject=d.get("subject", ""),
            date=d.get("date", ""),
            body=d.get("body", ""),
        )


@dataclass
class DigestItem:
    """One row in a digest (an event or a to-do).

    The provenance field is ``source_span`` -- the *verbatim* text from the source
    email that grounds this item's date. The plan's keystone is that a dated item
    with no source_span is a fabrication. Today's production data has only
    ``source_email_id`` (a message id), not a span; golden cases author the span
    explicitly so the no-fabrication metric is testable before Step 1.5 persists it.
    """

    kid: str                              # child name, or "Family"
    title: str
    section: str = "today"                # one of SECTION_ORDER
    kind: str = "event"                   # "event" | "todo"
    date: Optional[str] = None            # ISO date (YYYY-MM-DD) or None (undated)
    time: Optional[str] = None
    place: Optional[str] = None
    action: Optional[str] = None          # what the parent must do (for todos)
    brings: list = field(default_factory=list)   # logistics attached to the item
    source_email_id: Optional[str] = None
    source_span: Optional[str] = None     # verbatim grounding text (provenance)
    affordances: list = field(default_factory=list)
    hidden: bool = False                  # set-aside / trimmed
    hidden_reason: Optional[str] = None
    recoverable: bool = False             # reachable via one-tap Add when hidden
    priority: Optional[int] = None        # optional explicit lead-order hint (lower = leads)

    @staticmethod
    def from_dict(d: dict) -> "DigestItem":
        return DigestItem(
            # explicit null/"" -> NO_PILL (household/parent item); missing -> FAMILY
            kid=((d["kid"] or NO_PILL) if "kid" in d else FAMILY),
            title=d.get("title", ""),
            section=d.get("section", "today"),
            kind=d.get("kind", "event"),
            date=d.get("date"),
            time=d.get("time"),
            place=d.get("place"),
            action=d.get("action"),
            brings=list(d.get("brings", [])),
            source_email_id=d.get("source_email_id"),
            source_span=d.get("source_span"),
            affordances=list(d.get("affordances", [])),
            hidden=bool(d.get("hidden", False)),
            hidden_reason=d.get("hidden_reason"),
            recoverable=bool(d.get("recoverable", False)),
            priority=d.get("priority"),
        )

    def is_dated(self) -> bool:
        return bool(self.date)

    def is_actionable(self) -> bool:
        return self.kind == "todo" or self.action is not None


@dataclass
class Digest:
    """An ordered list of items. Order within the list is the render order, used by
    the ordering/lead metric. ``section`` on each item places it in a section."""

    items: list = field(default_factory=list)  # list[DigestItem], in render order

    @staticmethod
    def from_dict(d: dict) -> "Digest":
        return Digest(items=[DigestItem.from_dict(i) for i in d.get("items", [])])

    def visible(self) -> list:
        return [i for i in self.items if not i.hidden]

    def set_aside(self) -> list:
        return [i for i in self.items if i.hidden]


@dataclass
class GoldenCase:
    """One eval case: input emails + the expected A+ digest + a captured actual digest.

    For the golden->golden harness, ``actual`` is authored to represent a system's
    output (current or candidate). For a future real run, ``actual`` would be the
    structured export of an actual pipeline run over ``emails``.
    """

    id: str
    description: str = ""
    kind: str = "normal"                  # "normal" | "failure_seed"  (for set balance)
    seed_ref: str = ""                    # e.g. "RECALL_HIDE_AUDIT finding 1"
    emails: list = field(default_factory=list)     # list[Email]
    expected: Digest = field(default_factory=Digest)
    actual: Digest = field(default_factory=Digest)

    @staticmethod
    def from_dict(d: dict) -> "GoldenCase":
        return GoldenCase(
            id=str(d["id"]),
            description=d.get("description", ""),
            kind=d.get("kind", "normal"),
            seed_ref=d.get("seed_ref", ""),
            emails=[Email.from_dict(e) for e in d.get("emails", [])],
            expected=Digest.from_dict(d.get("expected", {})),
            actual=Digest.from_dict(d.get("actual", {})),
        )

    @staticmethod
    def load(path: str) -> "GoldenCase":
        with open(path, "r", encoding="utf-8") as fh:
            return GoldenCase.from_dict(json.load(fh))

    def to_dict(self) -> dict:
        return asdict(self)
