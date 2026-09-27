"""Offline rubric grader for the saved memory comparison runs. Invented
family and facts only."""

import json

import memory_rubric_score as grader

DAY1, DAY2 = "2026-09-16", "2026-09-17"


def _write_day(root, day, *, rows, letter, memory=None, requests=None):
    root.mkdir(parents=True, exist_ok=True)
    (root / f"{day}-parsed.json").write_text(json.dumps(
        {"events": [r for r in rows if "title" in r],
         "action_items": [r for r in rows if "task" in r]}))
    (root / f"{day}-letter.html").write_text(letter)
    if memory is not None:
        (root / f"{day}-memory.json").write_text(json.dumps(memory))
    if requests is not None:
        (root / f"{day}-provider-requests.json").write_text(json.dumps(requests))


RUBRIC = {
    "version": 1, "days": [DAY1, DAY2],
    "items": [
        {"id": "rsvp", "match": ["harvest fair", "rsvp"],
         "date": "2026-09-22", "source_id": "mail-7", "must": True},
        {"id": "no-junk", "match": ["wine tasting"], "absent": True},
    ],
}

GOOD_ROW = {"task": "RSVP for the Harvest Fair", "deadline": "2026-09-22",
            "source_email_id": "mail-7", "source_quote": "RSVP by Sep 22"}


def test_full_pass_but_uncalibrated_rubric_never_passes_gate(tmp_path):
    for day in (DAY1, DAY2):
        _write_day(tmp_path, day, rows=[GOOD_ROW],
                   letter="<p>RSVP for the Harvest Fair · Sep 22</p>",
                   requests=[{"messages": ["Harvest Fair RSVP by Sep 22"]}])
    scored = grader.score_arm(tmp_path, RUBRIC)
    assert scored["percent"] == 100.0
    assert scored["auto_grade"] == "A"
    assert scored["calibrated"] is False
    assert scored["passes_gate"] is False


def test_calibrated_pass_clears_gate(tmp_path):
    for day in (DAY1, DAY2):
        _write_day(tmp_path, day, rows=[GOOD_ROW],
                   letter="<p>RSVP for the Harvest Fair · Sep 22</p>")
    rubric = dict(RUBRIC, grade_thresholds=grader.DEFAULT_THRESHOLDS)
    assert grader.score_arm(tmp_path, rubric)["passes_gate"] is True


def test_day_two_lost_deadline_is_partial_and_named(tmp_path):
    _write_day(tmp_path, DAY1, rows=[GOOD_ROW],
               letter="<p>RSVP for the Harvest Fair · Sep 22</p>")
    lost = dict(GOOD_ROW, deadline="", source_email_id="", source_quote="")
    _write_day(tmp_path, DAY2, rows=[lost],
               letter="<p>RSVP for the Harvest Fair</p>",
               memory={"facts": [{"title": "Harvest Fair RSVP"}]})
    scored = grader.score_arm(
        tmp_path, dict(RUBRIC, grade_thresholds=grader.DEFAULT_THRESHOLDS))
    day2 = scored["items"][0]["days"][1]
    assert day2["verdict"] == "partial"
    assert day2["first_lost_stage"] == "date"
    assert "date 2026-09-22 lost" in day2["notes"]
    # A must-have that is not fully right blocks the gate.
    assert scored["must_have_failures"] == [f"rsvp@{DAY2}"]
    assert scored["passes_gate"] is False
    line = [text for text in grader.trace_lines({"arms": {"memory": scored}})
            if f"rsvp {DAY2}" in text][0]
    assert "partial" in line and "date 2026-09-22 lost" in line


def test_trace_names_the_stage_where_a_fact_disappeared(tmp_path):
    _write_day(tmp_path, DAY1, rows=[], letter="<p>Nothing</p>",
               requests=[{"messages": ["The Harvest Fair RSVP is due Sep 22"]}])
    _write_day(tmp_path, DAY2, rows=[], letter="<p>Nothing</p>",
               requests=[{"messages": ["no new mail"]}])
    scored = grader.score_arm(tmp_path, RUBRIC)
    day1, day2 = scored["items"][0]["days"]
    # The writer saw it on day one and dropped it.
    assert day1["first_lost_stage"] == "writer"
    # On day two it never reached the writer at all.
    assert day2["first_lost_stage"] == "writer_input"


def test_junk_in_letter_counts_against_the_grade(tmp_path):
    for day in (DAY1, DAY2):
        _write_day(tmp_path, day, rows=[GOOD_ROW],
                   letter="<p>RSVP for the Harvest Fair Sep 22. "
                          "Wine&nbsp;tasting Friday.</p>")
    scored = grader.score_arm(tmp_path, RUBRIC)
    assert scored["items"][1]["days"][0]["verdict"] == "miss"
    assert scored["percent"] == 50.0


def test_missing_artifacts_make_the_arm_unmeasured_not_failed(tmp_path):
    _write_day(tmp_path, DAY1, rows=[GOOD_ROW],
               letter="<p>RSVP for the Harvest Fair Sep 22</p>")
    scored = grader.score_arm(tmp_path, RUBRIC)  # no day-two files at all
    assert scored["unknown_checks"] == 2
    assert scored["auto_grade"] is None
    assert scored["passes_gate"] is False


def test_cli_writes_report_and_prints_trace(tmp_path, capsys):
    arm = tmp_path / "memory"
    for day in (DAY1, DAY2):
        _write_day(arm, day, rows=[GOOD_ROW],
                   letter="<p>RSVP for the Harvest Fair Sep 22</p>")
    rubric_path = tmp_path / "rubric.json"
    rubric_path.write_text(json.dumps(RUBRIC))
    out = tmp_path / "report.json"
    assert grader.main(["--rubric", str(rubric_path),
                        "--arm", f"memory={arm}", "--out", str(out)]) == 0
    report = json.loads(out.read_text())
    assert report["human_grade"] is None
    assert report["arms"]["memory"]["percent"] == 100.0
    assert "memory rsvp" in capsys.readouterr().out


def test_server_bound_context_words_and_source_count_as_letter_proof(tmp_path):
    from briefing_memory_display import _binding_marker

    row = {
        "section": "Later", "title": "School pickup policy",
        "fields": {"instructions": "Use the east gate for authorized pickup"},
        "item_id": "ctx-1", "memory_ref": "mem-1", "revision": 1,
        "source": {"source_id": "mail-7", "source_mailbox_user_id": "box-1",
                   "evidence_status": "verified"},
    }
    marker = _binding_marker([row], [], "owner-1", "snapshot-1")
    parsed = {"events": [], "action_items": [],
              "_memory_context_rows": [row],
              "_memory_context_binding": marker}
    memory = {"display": {"rows": [row], "binding": marker}}
    (tmp_path / f"{DAY1}-parsed.json").write_text(json.dumps(parsed))
    (tmp_path / f"{DAY1}-memory.json").write_text(json.dumps(memory))
    (tmp_path / f"{DAY1}-letter.html").write_text(
        "<p>School pickup policy: Use the east gate for authorized pickup</p>")
    rubric = {"version": 1, "days": [DAY1], "items": [{
        "id": "policy", "match": ["authorized", "pickup"],
        "source_id": "mail-7", "must": True,
    }]}

    scored = grader.score_arm(tmp_path, rubric)
    assert scored["items"][0]["days"][0]["verdict"] == "pass"

    # A changed row no longer matches the server's display binding.
    parsed["_memory_context_rows"][0]["source"]["source_id"] = "wrong-mail"
    (tmp_path / f"{DAY1}-parsed.json").write_text(json.dumps(parsed))
    scored = grader.score_arm(tmp_path, rubric)
    assert scored["items"][0]["days"][0]["verdict"] == "partial"


def test_old_source_day_word_in_bound_context_cannot_pass_day_two(tmp_path):
    from briefing_memory_display import _binding_marker

    row = {
        "section": "Later", "title": "School pickup policy",
        "fields": {"instructions": "Use the east gate today for pickup"},
        "item_id": "ctx-1", "memory_ref": "mem-1", "revision": 1,
        "source": {"source_id": "mail-7", "source_mailbox_user_id": "box-1",
                   "source_timestamp": "2026-09-14T12:00:00Z",
                   "evidence_status": "verified"},
    }
    marker = _binding_marker([row], [], "owner-1", "snapshot-1")
    parsed = {"events": [], "action_items": [],
              "_memory_context_rows": [row],
              "_memory_context_binding": marker}
    memory = {"display": {"rows": [row], "binding": marker}}
    (tmp_path / f"{DAY2}-parsed.json").write_text(json.dumps(parsed))
    (tmp_path / f"{DAY2}-memory.json").write_text(json.dumps(memory))
    (tmp_path / f"{DAY2}-letter.html").write_text(
        "<p>School pickup policy: Use the east gate today for pickup</p>")
    rubric = {"version": 1, "days": [DAY2], "items": [{
        "id": "policy", "match": ["east gate", "pickup"],
        "source_id": "mail-7", "must": True,
    }]}

    result = grader.score_arm(tmp_path, rubric)["items"][0]["days"][0]
    assert result["verdict"] == "partial"
    assert "stale source-day wording" in result["notes"]


def test_context_card_cannot_cover_wrong_source_on_matching_action(tmp_path):
    from briefing_memory_display import _binding_marker

    row = {
        "section": "Later", "title": "School pickup policy",
        "fields": {"instructions": "Use the east gate for pickup"},
        "item_id": "ctx-1", "memory_ref": "mem-1", "revision": 1,
        "source": {"source_id": "mail-7", "source_mailbox_user_id": "box-1",
                   "evidence_status": "verified"},
    }
    marker = _binding_marker([row], [], "owner-1", "snapshot-1")
    parsed = {"events": [], "action_items": [{
        "task": "Use the east gate for pickup", "source_email_id": "wrong-mail",
        "source_quote": "Use the east gate for pickup",
    }], "_memory_context_rows": [row], "_memory_context_binding": marker}
    memory = {"display": {"rows": [row], "binding": marker}}
    (tmp_path / f"{DAY1}-parsed.json").write_text(json.dumps(parsed))
    (tmp_path / f"{DAY1}-memory.json").write_text(json.dumps(memory))
    (tmp_path / f"{DAY1}-letter.html").write_text(
        "<p>Use the east gate for pickup</p>")
    rubric = {"version": 1, "days": [DAY1], "items": [{
        "id": "pickup", "match": ["east gate", "pickup"],
        "source_id": "mail-7", "must": True,
    }]}

    result = grader.score_arm(tmp_path, rubric)["items"][0]["days"][0]
    assert result["verdict"] == "partial"
    assert "source proof missing or wrong" in result["notes"]


def test_unbound_internal_display_request_is_not_a_written_row(tmp_path):
    parsed = {"events": [], "action_items": [],
              "_memory_context_display_requests": [{
                  "title": "School pickup policy",
                  "fields": {"instructions": "Use the east gate for pickup"},
              }]}
    (tmp_path / f"{DAY1}-parsed.json").write_text(json.dumps(parsed))
    (tmp_path / f"{DAY1}-letter.html").write_text(
        "<p>Use the east gate for pickup</p>")
    rubric = {"version": 1, "days": [DAY1], "items": [{
        "id": "pickup", "match": ["east gate", "pickup"],
        "source_id": "mail-7", "must": True,
    }]}

    result = grader.score_arm(tmp_path, rubric)["items"][0]["days"][0]
    assert result["stages"]["writer"] == "no"
    assert result["verdict"] == "partial"
