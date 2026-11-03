"""What the morning business report says about letter quality.

Founder, 2026-09-29, after a report listed 5 of 85 mistakes and hid the
rest: "i will not read it all, i need, instead, a summary of trends and
what you have fixed / what you are fixing next."

So this module never returns a list of individual mistakes. It returns:

* problem trends: for each kind of mistake, how many families' letters had
  it yesterday, next to the daily average over the week before. Two graders
  feed it, both reading the letters Gmail actually received:
  the overnight fact-check (``business_report_quality_reviews``: a date,
  time, place, kid or to-do that disagrees with the source email) and the
  nightly letter check (``letter_standard`` rows in
  ``digest_quality_events``: repeats, old items, grown-up stuff, long to-do
  lists, everyday rules shown as to-dos, and the rest of
  docs/LETTER_STANDARD.md).
* work: what shipped in the last week (Production Log) and what is being
  worked on now (Cursor Tasks), in the boards' own plain-English titles.

Read-only. Never fetches mail, never calls a model, never writes a row.
Every reader fails soft to ``status: unavailable`` so the report can say it
could not check, instead of printing a zero.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Mapping, Optional
from zoneinfo import ZoneInfo

import db_portable

ET = ZoneInfo("America/New_York")
WEEK_DAYS = 7

PRODUCTION_LOG_DB = "48bcff01-715c-4a9e-a511-b1b083b98561"
CURSOR_TASKS_DB = "3bd4f2f9-9ec5-80d9-aa98-e9b886d68761"

# One plain-English name per kind of mistake. Kinds that a parent would read
# as the same mistake share a key (a wrong kid name is a wrong kid name,
# whichever grader caught it).
FACT_KINDS = {
    "wrong_date": ("wrong_date", "Wrong date"),
    "missing_date": ("missing_date", "Date missing when the email gave one"),
    "wrong_time": ("wrong_time", "Wrong time"),
    "wrong_location": ("wrong_place", "Wrong place"),
    "wrong_child": ("wrong_kid", "Wrong kid name"),
    "wrong_action": ("wrong_todo", "To-do says the wrong thing"),
    "unsupported_instruction": ("made_up", "Instruction the email never gave"),
}
STANDARD_KINDS = {
    "kid_life_only": ("grown_up", "Grown-up stuff in a kid letter"),
    "one_fact_one_row": ("repeat", "Same thing said twice"),
    "canceled_replaces_live": ("canceled_still_on", "Canceled event still shown as on"),
    "canceled_has_its_day": ("canceled_no_day", "Cancellation with no day"),
    "nothing_past": ("old_items", "Old items still showing"),
    "right_day_heading": ("wrong_day_heading", "Item under the wrong day"),
    "evening_is_about_tomorrow": ("evening_today", "Evening letter lists things already over"),
    "already_happened": ("already_over", "Letter lists something from earlier in the day"),
    "change_leads": ("change_not_first", "A cancellation or change did not lead the letter"),
    "kid_pill_is_registered": ("wrong_kid", "Wrong kid name"),
    "kid_pill_matches_words": ("wrong_kid", "Wrong kid name"),
    "fits_in_gmail": ("too_long", "Letter too long for Gmail"),
    "subject_in_body": ("subject_mismatch", "Subject line names something not in the letter"),
    "preheader_in_body": ("subject_mismatch", "Subject line names something not in the letter"),
    "never_says_clear": ("says_clear", "Told a parent the day is clear"),
    "highlights_are_real": ("opening_box", "Opening box lists the wrong things"),
    "clean_titles": ("broken_titles", "Broken or cut-off title"),
    "not_empty": ("empty", "Empty letter"),
    "todo_is_a_task": ("everyday_rule", "General ask or everyday rule shown as a to-do"),
    "short_todo_list": ("long_todo", "To-do list longer than five"),
}
# Always shown first, even at zero (founder 2026-09-29: "YOU CANNOT GET A
# DATE WRONG").
PINNED_KIND = "wrong_date"
LABELS = {key: label for key, label in list(FACT_KINDS.values()) + list(STANDARD_KINDS.values())}
# The letter check counts its hard rules plus the two "extra work" rules
# (founder 2026-09-28, Ashley Deitch). The headline number, "a mistake a
# parent would notice", is every fact-check finding plus the hard rules;
# the extra-work kinds show as trend lines only.
_EXTRA_WORK_RULES = frozenset({"todo_is_a_task", "short_todo_list"})
_EXTRA_WORK_KINDS = frozenset({"everyday_rule", "long_todo"})
# A kind the graders started counting on this day has no week-before
# average from the days before it (they could not have had it).
KIND_SINCE = {"everyday_rule": date(2026, 9, 30), "long_todo": date(2026, 9, 30)}


def _email(value: Any) -> str:
    return str(value or "").strip().lower()


def _et_day(value: Any) -> Optional[date]:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        stamp = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(ET).date()


def _fact_check_by_day(db, first: date, last: date) -> Dict[date, Dict[str, Any]]:
    """{day: {"checked": {email}, "kinds": {key: {email}}}} from the fact-check."""
    try:
        from business_report_quality import RUBRIC_VERSION
    except Exception:  # noqa: BLE001
        RUBRIC_VERSION = None
    start = datetime.combine(first, datetime.min.time(), ET).astimezone(timezone.utc)
    end = datetime.combine(last + timedelta(days=1), datetime.min.time(), ET).astimezone(timezone.utc)
    with db._connection() as conn:
        if not db_portable.table_exists(conn, "business_report_quality_reviews"):
            return {}
        # sent_at is stored as ISO with an offset; the window is widened by a
        # day on each side and the exact Eastern day is decided in Python.
        rows = conn.execute(
            "SELECT email, sent_at, rubric_version, findings_json "
            "FROM business_report_quality_reviews WHERE sent_at >= ? AND sent_at < ? "
            # An unreviewed letter (reviewer down, no source readable) is not
            # a clean letter; it is not counted at all.
            "AND review_status IN ('complete', 'partial')",
            ((start - timedelta(days=1)).isoformat(), (end + timedelta(days=1)).isoformat()),
        ).fetchall()
    out: Dict[date, Dict[str, Any]] = {}
    for row in rows:
        email, sent_at, version, findings_json = (row[0], row[1], row[2], row[3])
        if RUBRIC_VERSION and version != RUBRIC_VERSION:
            continue
        day = _et_day(sent_at)
        if day is None or day < first or day > last:
            continue
        who = _email(email)
        if not who:
            continue
        bucket = out.setdefault(day, {"checked": set(), "kinds": {}})
        bucket["checked"].add(who)
        try:
            findings = json.loads(findings_json or "[]")
        except (TypeError, ValueError):
            findings = []
        for finding in findings if isinstance(findings, list) else []:
            if not isinstance(finding, Mapping):
                continue
            kind = FACT_KINDS.get(str(finding.get("category") or "").strip().lower())
            if kind:
                bucket["kinds"].setdefault(kind[0], set()).add(who)
    return out


def _standard_by_day(db, first: date, last: date) -> Dict[date, Dict[str, Any]]:
    """One read of the nightly letter check (its rows are written the night
    after the letter's day), bucketed by the day the letter was for."""
    import letter_standard
    with db._connection() as conn:
        rows = conn.execute(
            "SELECT detail FROM digest_quality_events WHERE created_at >= ? AND kind = ?",
            (first.isoformat(), "letter_standard"),
        ).fetchall()
    latest: Dict[Any, Mapping[str, Any]] = {}
    for row in rows:
        try:
            rec = json.loads(row[0] or "")
        except (TypeError, ValueError):
            continue
        if not isinstance(rec, Mapping):
            continue
        if rec.get("standard_version") != letter_standard.STANDARD_VERSION:
            continue
        latest[(rec.get("report_day"), rec.get("digest_history_id"))] = rec  # latest wins
    out: Dict[date, Dict[str, Any]] = {}
    for rec in latest.values():
        try:
            day = date.fromisoformat(str(rec.get("report_day") or "")[:10])
        except ValueError:
            continue
        if day < first or day > last or rec.get("html_source") == "missing":
            continue
        who = _email(rec.get("email"))
        findings = [f for f in rec.get("findings") or [] if isinstance(f, Mapping)]
        if not who or any(f.get("rule") == "ungradable" for f in findings):
            continue
        bucket = out.setdefault(day, {"checked": set(), "kinds": {}})
        bucket["checked"].add(who)
        for finding in findings:
            rule = finding.get("rule")
            kind = STANDARD_KINDS.get(rule)
            if not kind or str(finding.get("detail") or "").startswith("check crashed"):
                continue
            if not (finding.get("hard") or rule in _EXTRA_WORK_RULES):
                continue
            bucket["kinds"].setdefault(kind[0], set()).add(who)
    return out


def _merge(*sources: Mapping[date, Mapping[str, Any]]) -> Dict[date, Dict[str, Any]]:
    out: Dict[date, Dict[str, Any]] = {}
    for source in sources:
        for day, bucket in source.items():
            target = out.setdefault(day, {"checked": set(), "kinds": {}})
            target["checked"] |= set(bucket.get("checked") or ())
            for key, who in (bucket.get("kinds") or {}).items():
                target["kinds"].setdefault(key, set()).update(who)
    return out


def summarize(by_day: Mapping[date, Mapping[str, Any]], report_day: date) -> Dict[str, Any]:
    """Pure. Yesterday against the daily average of the week before."""
    today = by_day.get(report_day)
    prior_days = [report_day - timedelta(days=n) for n in range(1, WEEK_DAYS + 1)]
    prior_pairs = [(d, by_day[d]) for d in prior_days if d in by_day and by_day[d].get("checked")]
    prior = [bucket for _d, bucket in prior_pairs]
    if not today or not today.get("checked"):
        return {"status": "unavailable", "kinds": [], "prior_days": len(prior)}

    def with_mistake(bucket):
        hit = set()
        for key, who in (bucket.get("kinds") or {}).items():
            if key not in _EXTRA_WORK_KINDS:
                hit |= set(who)
        return hit & set(bucket.get("checked") or ())

    def avg(values):
        return (sum(values) / len(values)) if values else None

    keys = set(today["kinds"]) | {PINNED_KIND}
    for bucket in prior:
        keys |= set(bucket["kinds"])
    kinds = []
    for key in keys:
        now = len(today["kinds"].get(key) or ())
        since = KIND_SINCE.get(key)
        before = avg([len(b["kinds"].get(key) or ()) for d, b in prior_pairs
                      if since is None or d >= since])
        if key != PINNED_KIND and not now and not before:
            continue
        kinds.append({"key": key, "label": LABELS.get(key, key), "families": now,
                      "week_avg": before})
    kinds.sort(key=lambda k: (k["key"] != PINNED_KIND, -k["families"],
                              -(k["week_avg"] or 0), k["label"]))
    checked = len(today["checked"])
    return {
        "status": "complete",
        "checked": checked,
        "with_mistake": len(with_mistake(today)),
        "week_avg_checked": avg([len(b["checked"]) for b in prior]),
        "week_avg_with_mistake": avg([len(with_mistake(b)) for b in prior]),
        "prior_days": len(prior),
        "kinds": kinds,
    }


def problem_trends(db, report_day: date, delivered: Optional[int] = None) -> Dict[str, Any]:
    """Yesterday's mistakes by kind, next to the week before. Never raises.

    ``delivered`` is how many letters went out that day; a grader with
    nothing for a day letters went out is named as not read, never silently
    left out of the number."""
    first = report_day - timedelta(days=WEEK_DAYS)
    sources = []
    notes = []
    for reader, name in ((_fact_check_by_day, "fact-check"), (_standard_by_day, "letter check")):
        try:
            found = reader(db, first, report_day)
        except Exception:  # noqa: BLE001
            notes.append(name)
            continue
        if delivered and not (found.get(report_day) or {}).get("checked"):
            notes.append(name)
        sources.append(found)
    if not sources:
        return {"status": "unavailable", "kinds": [], "unread": notes}
    result = summarize(_merge(*sources), report_day)
    result["unread"] = notes
    return result


def list_fact_mistakes(db, kind: str = "wrong_date", days: int = 7,
                       now: Optional[datetime] = None) -> List[Dict[str, str]]:
    """Every fact-check finding of one kind in the last ``days`` Eastern
    days, newest first, for the founder's page (never the email). Each row:
    day, family, and the reviewer's sentence saying what the letter got wrong
    and what the email said.
    ``kind`` is a FACT_KINDS category ("wrong_date") or "all"."""
    try:
        from business_report_quality import RUBRIC_VERSION
    except Exception:  # noqa: BLE001
        RUBRIC_VERSION = None
    now = now or datetime.now(timezone.utc)
    first = now.astimezone(ET).date() - timedelta(days=max(1, int(days)))
    with db._connection() as conn:
        if not db_portable.table_exists(conn, "business_report_quality_reviews"):
            return []
        rows = conn.execute(
            "SELECT email, sent_at, rubric_version, findings_json "
            "FROM business_report_quality_reviews WHERE sent_at >= ? "
            "AND review_status IN ('complete', 'partial')",
            ((first - timedelta(days=1)).isoformat(),),
        ).fetchall()
    out = []
    for row in rows:
        email, sent_at, version, findings_json = row[0], row[1], row[2], row[3]
        if RUBRIC_VERSION and version != RUBRIC_VERSION:
            continue
        day = _et_day(sent_at)
        if day is None or day < first:
            continue
        try:
            findings = json.loads(findings_json or "[]")
        except (TypeError, ValueError):
            continue
        for finding in findings if isinstance(findings, list) else []:
            if not isinstance(finding, Mapping):
                continue
            category = str(finding.get("category") or "").strip().lower()
            if kind != "all" and category != kind:
                continue
            # The quotes themselves are never stored (source bodies stay out
            # of the cache on purpose); the reviewer's sentence says both sides.
            out.append({
                "day": day.isoformat(),
                "sent_at": str(sent_at or ""),
                "family": str(email or ""),
                "kind": FACT_KINDS.get(category, (category, category))[1],
                "summary": " ".join(str(finding.get("summary") or "").split()),
            })
    out.sort(key=lambda item: (item["sent_at"], item["family"]), reverse=True)
    return out


# ---------------------------------------------------------------------------
# What we fixed, what we are fixing next
# ---------------------------------------------------------------------------

_LIVE = {"live", "verified", "shipped"}
_MERGED = {"merged", "verifying"}
_ACTIVE_COLUMNS = {"build", "test", "review", "merge", "ship", "in progress"}
_COLUMN_WORDS = {"build": "being built", "test": "being tested", "review": "in review",
                 "merge": "ready to merge", "ship": "ready to ship",
                 "in progress": "being built"}


def _props(page: Mapping[str, Any]) -> Mapping[str, Any]:
    props = page.get("properties") if isinstance(page, Mapping) else None
    return props if isinstance(props, Mapping) else (page or {})


def _prop(page, name) -> str:
    value = _props(page).get(name)
    if isinstance(value, Mapping):
        value = value.get("name") or value.get("start") or value.get("plain_text")
    return " ".join(str(value or "").split())


def _query(notion_client, database_id, since: Optional[date] = None) -> List[Mapping[str, Any]]:
    """Rows of one board. With ``since``, only rows dated on or after it, so
    the report never walks the whole Production Log on the one web worker."""
    raw = getattr(notion_client, "_client", None)
    parse = getattr(notion_client, "_parse_database_row", None)
    if since is not None and raw is not None and callable(parse):
        out, cursor = [], None
        for _page in range(10):
            kwargs = {"database_id": database_id, "page_size": 100,
                      "filter": {"property": "Date", "date": {"on_or_after": since.isoformat()}}}
            if cursor:
                kwargs["start_cursor"] = cursor
            resp = raw.databases.query(**kwargs)
            out.extend(parse(page) for page in resp.get("results", []))
            if not resp.get("has_more"):
                break
            cursor = resp.get("next_cursor")
        return out
    return list(notion_client.query_database_pages(database_id=database_id) or [])


def shipped(pages: Iterable[Mapping[str, Any]], report_day: date, limit: Optional[int] = 6) -> List[Dict[str, str]]:
    """Fixes that merged in the week up to the report day, or merged earlier
    in the month and went live this week (a batched deploy can take days)."""
    first = report_day - timedelta(days=WEEK_DAYS - 1)
    month = report_day - timedelta(days=30)
    out = []
    for page in pages or []:
        status = _prop(page, "Status").lower()
        kind = _prop(page, "Type").lower()
        if kind and kind not in ("fix shipped", "revert"):
            continue
        if status not in _LIVE | _MERGED:
            continue
        try:
            when = date.fromisoformat(_prop(page, "Date")[:10])
        except ValueError:
            continue
        edited = _et_day(page.get("last_edited_time"))
        recent = first <= when <= report_day + timedelta(days=1)
        went_live = (status in _LIVE and month <= when and edited is not None
                     and edited >= first)
        if not (recent or went_live):
            continue
        title = _prop(page, "What") or " ".join(str(page.get("title") or "").split())
        if not title:
            continue
        out.append({"title": title, "live": status in _LIVE, "date": when.isoformat()})
    out.sort(key=lambda item: (item["date"], item["live"]), reverse=True)
    return out if limit is None else out[:limit]


def in_flight(pages: Iterable[Mapping[str, Any]], limit: Optional[int] = 5) -> List[Dict[str, str]]:
    """Work being done now, newest first. Waiting-on-Alix cards are separate."""
    out = []
    for page in pages or []:
        column = _prop(page, "Column").lower()
        status = _prop(page, "Status").lower()
        if status == "done" or column not in _ACTIVE_COLUMNS:
            continue
        title = _prop(page, "Name") or " ".join(str(page.get("title") or "").split())
        if not title:
            continue
        out.append({"title": title, "where": _COLUMN_WORDS.get(column, column),
                    "edited": str(page.get("last_edited_time") or "")})
    out.sort(key=lambda item: item["edited"], reverse=True)
    return out if limit is None else out[:limit]


def work_status(notion_client, report_day: date, task_pages=None) -> Dict[str, Any]:
    """Never raises. ``task_pages`` lets the caller reuse its Cursor Tasks read."""
    if notion_client is None:
        return {"status": "unavailable", "shipped": [], "next": []}
    result = {"status": "complete", "shipped": [], "next": []}
    try:
        every = shipped(_query(notion_client, PRODUCTION_LOG_DB,
                               since=report_day - timedelta(days=30)), report_day, limit=None)
        result["shipped"], result["shipped_more"] = every[:6], max(0, len(every) - 6)
    except Exception:  # noqa: BLE001
        result["status"] = "partial"
        result["shipped_unavailable"] = True
    try:
        pages = task_pages if task_pages is not None else _query(notion_client, CURSOR_TASKS_DB)
        every = in_flight(pages, limit=None)
        result["next"], result["next_more"] = every[:5], max(0, len(every) - 5)
    except Exception:  # noqa: BLE001
        result["status"] = "partial"
        result["next_unavailable"] = True
    return result


__all__ = ["problem_trends", "summarize", "list_fact_mistakes", "work_status", "shipped", "in_flight",
           "FACT_KINDS", "STANDARD_KINDS", "LABELS", "PINNED_KIND"]
