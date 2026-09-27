"""Grade a saved memory comparison run against a written rubric, offline.

The paid no-send comparison saves, per arm and per day, what the writer was
asked (``{day}-provider-requests.json``, newer runs only), what it wrote
(``{day}-parsed.json``), what memory held (``{day}-memory.json``) and the
letter (``{day}-letter.html``). Until now a person read those files and
graded them by hand, and the runner always said ``not_measured``.

This module does the same read automatically and, for every rubric fact,
names the first stage where it went missing:

    writer_input -> writer -> render      (memory is reported alongside)

so "Homecoming RSVP: in the input, written, deadline lost" tells us what to
fix. It makes no network call, reads nothing outside the given folders, and
never writes anywhere but the optional output path.

The rubric is private (it names real school facts) and lives outside git.
Its shape::

    {
      "version": 1,
      "days": ["2026-09-16", "2026-09-17"],
      "grade_thresholds": [[93, "A"], [90, "A-"], [87, "B+"], ...],  # optional
      "items": [
        {"id": "homecoming-rsvp", "label": "Homecoming RSVP by Sep 22",
         "match": ["homecoming", "rsvp"],       # all must appear
         "date": "2026-09-22",                  # optional date or deadline
         "source_id": "gmail-id",               # optional
         "days": ["2026-09-16", "2026-09-17"],  # optional, default all
         "must": true},                         # a must-have fact
        {"id": "no-adult-junk", "match": ["wine tasting"], "absent": true}
      ]
    }

Without ``grade_thresholds`` the letter grade is marked ``calibrated: false``
and can never pass the launch gate: the default scale is a placeholder until
it has been checked against runs a person already graded.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import html as _html
import json
import re
from pathlib import Path

from briefing_memory_display import memory_context_binding_digest

STAGES = ("writer_input", "writer", "render")
GATE_GRADE = "B+"
_GRADE_ORDER = ["F", "D-", "D", "D+", "C-", "C", "C+", "B-", "B", "B+",
                "A-", "A", "A+"]
# Placeholder scale. Not calibrated: a rubric must supply its own
# ``grade_thresholds`` before an automatic grade can pass the gate.
DEFAULT_THRESHOLDS = [[93, "A"], [90, "A-"], [87, "B+"], [83, "B"],
                      [80, "B-"], [77, "C+"], [73, "C"], [70, "C-"],
                      [60, "D"], [0, "F"]]
# A must-have fact that is not fully right on every required day caps the
# grade here, one step below the gate.
MUST_HAVE_CAP = "B"


def _norm(text):
    text = str(text or "")
    text = (text.replace("’", "'").replace("‘", "'")
            .replace("“", '"').replace("”", '"')
            .replace("–", "-").replace("—", "-"))
    return re.sub(r"\s+", " ", text).strip().casefold()


def _html_text(markup):
    markup = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", str(markup or ""))
    markup = re.sub(r"(?s)<!--.*?-->", " ", markup)
    return _norm(_html.unescape(re.sub(r"<[^>]+>", " ", markup)))


def _strings(value):
    """Every string inside a JSON value, depth first."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def _has_all(text, keywords):
    return all(_norm(word) in text for word in keywords)


def _date_forms(iso):
    try:
        day = _dt.date.fromisoformat(str(iso)[:10])
    except ValueError:
        return [_norm(iso)]
    month_short = day.strftime("%b")
    month_long = day.strftime("%B")
    return [_norm(form) for form in (
        day.isoformat(), f"{month_short} {day.day}", f"{month_long} {day.day}",
        f"{day.month}/{day.day}")]


def _load_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _bound_context_rows(parsed, memory):
    """Only grade context rows that match the server's saved binding."""
    if not isinstance(parsed, dict) or not isinstance(memory, dict):
        return []
    rows = parsed.get("_memory_context_rows")
    marker = parsed.get("_memory_context_binding")
    display = memory.get("display")
    if (not isinstance(rows, list) or not isinstance(marker, dict)
            or not isinstance(display, dict) or rows != display.get("rows")
            or marker != display.get("binding")):
        return []
    try:
        if marker.get("binding_digest") != memory_context_binding_digest(
                marker, rows):
            return []
    except (KeyError, TypeError, ValueError):
        return []
    bound = []
    for identity in marker.get("rows") or []:
        if not isinstance(identity, dict):
            continue
        index = identity.get("row_index")
        if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(rows):
            continue
        row = rows[index]
        if not isinstance(row, dict) or any((
                row.get("section") != identity.get("section"),
                row.get("item_id") != identity.get("item_id"),
                row.get("memory_ref") != identity.get("memory_ref"),
                row.get("revision") != identity.get("expected_revision"))):
            continue
        bound.append({**row, "_rubric_bound_context": True})
    return bound


def _writer_rows(parsed, memory=None):
    rows = []
    if isinstance(parsed, dict):
        for key, value in parsed.items():
            # Private transports and accounting are not letter rows. The
            # server-bound display rows are added separately below.
            if key.startswith("_"):
                continue
            if isinstance(value, list):
                rows.extend(row for row in value if isinstance(row, dict))
        rows.extend(_bound_context_rows(parsed, memory))
    return rows


_ROW_TEXT_KEYS = ("title", "task", "description", "location", "child",
                  "detail", "notes", "summary")
_ROW_DATE_KEYS = ("date", "deadline", "start_time", "end_date", "due")


def _row_text(row):
    words = [str(row.get(key) or "") for key in _ROW_TEXT_KEYS]
    if row.get("_rubric_bound_context") and isinstance(row.get("fields"), dict):
        words.extend(str(value) for value in row["fields"].values()
                     if isinstance(value, str))
    return _norm(" ".join(words))


def _row_has_date(row, iso):
    stamps = " ".join(str(row.get(key) or "") for key in _ROW_DATE_KEYS)
    return str(iso)[:10] in stamps


def _row_source_ok(row, source_id):
    if row.get("_rubric_bound_context"):
        source = row.get("source")
        if not isinstance(source, dict):
            return False
        row_source = str(source.get("source_id") or source.get("source_email_id") or "")
        mailbox = str(source.get("source_mailbox_user_id") or
                      source.get("mailbox_user_id") or "")
        return bool(row_source and mailbox and row.get("memory_ref")
                    and source.get("evidence_status") == "verified"
                    and (not source_id or row_source == str(source_id)))
    row_source = str(row.get("source_email_id") or row.get("gmail_id") or "")
    receipt = row.get("_memory_source_receipt")
    if isinstance(receipt, dict) and not row_source:
        row_source = str(receipt.get("source_email_id") or "")
    if source_id and row_source != str(source_id):
        return False
    return bool(row.get("source_quote") or row.get("_source_binding_ref") or
                isinstance(receipt, dict))


_SOURCE_DAY_WORDS = re.compile(
    r"\b(?:today|tomorrow|yesterday|tonight|this morning|this afternoon|"
    r"this evening)\b", re.IGNORECASE)


def _stale_source_day_words(row, day):
    if not row.get("_rubric_bound_context"):
        return False
    source = row.get("source") or {}
    source_day = str(source.get("source_timestamp") or "")[:10]
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", source_day) or source_day == day:
        return False
    fields = row.get("fields") or {}
    words = " ".join([str(row.get("title") or ""), *[
        value for value in fields.values() if isinstance(value, str)]])
    return bool(_SOURCE_DAY_WORDS.search(words))


def _score_item_day(item, day, files):
    keywords = [word for word in (item.get("match") or []) if str(word).strip()]
    expected_date = item.get("date")
    source_id = item.get("source_id")
    result = {"day": day, "stages": {}, "notes": []}

    requests = files.get("requests")
    if requests is None:
        result["stages"]["writer_input"] = "unknown"
    else:
        request_text = _norm(" ".join(_strings(requests)))
        result["stages"]["writer_input"] = (
            "yes" if _has_all(request_text, keywords) else "no")

    rows = [row for row in _writer_rows(files.get("parsed"), files.get("memory"))
            if _has_all(_row_text(row), keywords)]
    result["stages"]["writer"] = "yes" if rows else "no"

    memory = files.get("memory")
    if memory is None:
        result["memory"] = "unknown"
    else:
        memory_text = _norm(" ".join(_strings(memory)))
        result["memory"] = "yes" if _has_all(memory_text, keywords) else "no"

    letter = files.get("letter")
    if letter is None:
        result["stages"]["render"] = "unknown"
    else:
        result["stages"]["render"] = (
            "yes" if _has_all(letter, keywords) else "no")

    if item.get("absent"):
        present = result["stages"]["render"] == "yes"
        result["verdict"] = ("unknown" if letter is None else
                             "miss" if present else "pass")
        if present:
            result["notes"].append("should not be in the letter")
        return result

    date_ok = True
    if expected_date:
        date_ok = any(_row_has_date(row, expected_date) for row in rows) or (
            letter is not None and any(form in letter
                                       for form in _date_forms(expected_date)))
        if not date_ok:
            result["notes"].append(f"date {expected_date} lost")
    source_ok = True
    if source_id or rows:
        operational_rows = [row for row in rows
                            if not row.get("_rubric_bound_context")]
        proof_rows = operational_rows or rows
        source_ok = any(_row_source_ok(row, source_id) for row in proof_rows)
        if not source_ok:
            result["notes"].append("source proof missing or wrong")
    temporal_ok = not any(_stale_source_day_words(row, day) for row in rows)
    if not temporal_ok:
        result["notes"].append("stale source-day wording")

    if letter is None:
        result["verdict"] = "unknown"
    elif result["stages"]["render"] != "yes":
        result["verdict"] = "miss"
    elif date_ok and source_ok and temporal_ok:
        result["verdict"] = "pass"
    else:
        result["verdict"] = "partial"

    for stage in STAGES:
        if result["stages"].get(stage) == "no":
            result["first_lost_stage"] = stage
            break
    else:
        if result["verdict"] == "partial":
            result["first_lost_stage"] = (
                "date" if not date_ok else
                "source_proof" if not source_ok else "temporal")
    return result


def _grade(percent, thresholds):
    for minimum, grade in sorted(thresholds, key=lambda pair: -pair[0]):
        if percent >= minimum:
            return grade
    return "F"


def _rank(grade):
    try:
        return _GRADE_ORDER.index(grade)
    except ValueError:
        return -1


def load_arm_files(artifact_dir, day):
    root = Path(artifact_dir)
    letter_path = root / f"{day}-letter.html"
    try:
        letter = _html_text(letter_path.read_text(encoding="utf-8"))
    except OSError:
        letter = None
    return {
        "requests": _load_json(root / f"{day}-provider-requests.json"),
        "parsed": _load_json(root / f"{day}-parsed.json"),
        "memory": _load_json(root / f"{day}-memory.json"),
        "letter": letter,
    }


def score_arm(artifact_dir, rubric, *, loader=load_arm_files):
    days = list(rubric.get("days") or [])
    per_day_files = {day: loader(artifact_dir, day) for day in days}
    thresholds = rubric.get("grade_thresholds")
    calibrated = bool(thresholds)
    thresholds = thresholds or DEFAULT_THRESHOLDS

    items, points, possible, unknown = [], 0.0, 0, 0
    must_failures = []
    for item in rubric.get("items") or []:
        item_days = list(item.get("days") or days)
        results = [_score_item_day(item, day, per_day_files[day])
                   for day in item_days if day in per_day_files]
        for day_result in results:
            verdict = day_result["verdict"]
            if verdict == "unknown":
                unknown += 1
                continue
            possible += 1
            points += {"pass": 1.0, "partial": 0.5}.get(verdict, 0.0)
            if item.get("must") and verdict != "pass":
                must_failures.append(f"{item.get('id')}@{day_result['day']}")
        items.append({"id": item.get("id"), "label": item.get("label"),
                      "must": bool(item.get("must")),
                      "absent": bool(item.get("absent")), "days": results})

    percent = round(100.0 * points / possible, 1) if possible else None
    grade = _grade(percent, thresholds) if percent is not None else None
    if grade and must_failures and _rank(grade) > _rank(MUST_HAVE_CAP):
        grade = MUST_HAVE_CAP
    measurable = possible > 0 and unknown == 0
    return {
        "percent": percent,
        "points": points,
        "possible": possible,
        "unknown_checks": unknown,
        "auto_grade": grade if measurable else None,
        "calibrated": calibrated,
        "must_have_failures": must_failures,
        "passes_gate": bool(measurable and calibrated and grade and
                            _rank(grade) >= _rank(GATE_GRADE)),
        "items": items,
    }


def score_comparison(arm_dirs, rubric):
    """``arm_dirs`` maps arm name to that arm's artifacts folder."""
    return {
        "rubric_version": rubric.get("version"),
        "gate": GATE_GRADE,
        "human_grade": None,
        "arms": {arm: score_arm(path, rubric)
                 for arm, path in sorted(arm_dirs.items())},
    }


def trace_lines(report):
    """One plain line per fact per day, e.g.
    ``memory homecoming-rsvp 2026-09-17: partial (date 2026-09-22 lost)``."""
    lines = []
    for arm, scored in (report.get("arms") or {}).items():
        for item in scored["items"]:
            for day in item["days"]:
                stages = ", ".join(
                    f"{stage} {day['stages'].get(stage, '?')}"
                    for stage in STAGES)
                why = "; ".join(day["notes"])
                lost = day.get("first_lost_stage")
                lines.append(
                    f"{arm} {item['id']} {day['day']}: {day['verdict']}"
                    + (f", lost at {lost}" if lost else "")
                    + f" [{stages}; memory {day.get('memory', '?')}]"
                    + (f" ({why})" if why else ""))
    return lines


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--rubric", required=True)
    parser.add_argument("--arm", action="append", required=True,
                        help="name=artifacts_dir, repeatable")
    parser.add_argument("--out")
    args = parser.parse_args(argv)
    rubric = json.loads(Path(args.rubric).read_text(encoding="utf-8"))
    arm_dirs = dict(value.split("=", 1) for value in args.arm)
    report = score_comparison(arm_dirs, rubric)
    if args.out:
        Path(args.out).write_text(json.dumps(report, indent=2, sort_keys=True),
                                  encoding="utf-8")
    for arm, scored in report["arms"].items():
        print(f"{arm}: {scored['auto_grade'] or 'not_measured'} "
              f"({scored['percent']}%, calibrated={scored['calibrated']}, "
              f"must-have misses={len(scored['must_have_failures'])})")
    for line in trace_lines(report):
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
