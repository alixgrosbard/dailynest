from copy import deepcopy
from datetime import datetime, timezone
import json
import os
import sqlite3

from letter_ledger_renderer import render_journal_letter
from letter_ledger_shadow import _household_key, run_application_shadow


def graph_fixture():
    return {
        "facts": [
            {"fact_id": "event", "fact_type": "event", "title": "Rising Ballers: first class",
             "child": "Areef", "visibility": "show", "source_links": [{"label": "See email", "url": "https://mail/1"}]},
            {"fact_id": "prep", "fact_type": "requirement", "title": "Pack water bottle and sneakers",
             "child": "Areef", "visibility": "show", "source_links": [{"label": "See email", "url": "https://mail/2"}]},
            {"fact_id": "half", "fact_type": "event", "title": "ECFS: 2nd Grade half day",
             "child": "Lucie", "visibility": "show", "source_links": [{"label": "See email", "url": "https://mail/3"}]},
            {"fact_id": "todo", "fact_type": "action", "title": "Sign camp waiver",
             "child": None, "visibility": "show", "source_links": [{"label": "See email", "url": "https://mail/4"}]},
            {"fact_id": "done", "fact_type": "event", "title": "Old party",
             "child": None, "visibility": "resolved", "source_links": []},
        ],
        "occurrences": [
            {"occurrence_id": "o-half", "fact_id": "half", "date": "2026-09-10", "time": "12:00", "location": "ECFS"},
            {"occurrence_id": "o-event", "fact_id": "event", "date": "2026-09-08", "time": "16:30", "location": "All Angels Church"},
            {"occurrence_id": "o-prep", "fact_id": "prep", "date": "2026-09-08", "time": None, "location": None},
        ],
        "relationships": [
            {"relationship_id": "r1", "from_fact_id": "prep", "from_occurrence_id": None,
             "to_fact_id": "event", "to_occurrence_id": "o-event", "relationship_type": "requirement"},
        ],
    }


def test_renderer_is_chronological_nests_exact_context_and_keeps_see_email():
    graph = graph_fixture()
    before = deepcopy(graph)
    html, text = render_journal_letter(graph, as_of="2026-09-07")
    assert html.index("Rising Ballers") < html.index("2nd Grade half day")
    assert html.index("Pack water bottle") > html.index("Rising Ballers")
    assert html.count("Pack water bottle") == 1
    assert "To-do" in html and html.count("Sign camp waiver") == 1
    assert html.count("See email") == 4
    assert "Old party" not in html
    assert graph == before
    assert "All Angels Church" in text


def test_renderer_has_truthful_empty_state():
    html, text = render_journal_letter(
        {"facts": [], "occurrences": [], "relationships": []},
        as_of="2026-09-07")
    assert "No upcoming kid information is confirmed yet" not in html
    assert "needs source review" in html.lower()
    assert "needs source review" in text.lower()


def test_renderer_carries_far_future_and_never_drops_undated_facts():
    graph = {"facts": [
        {"fact_id": "near", "fact_type": "event", "title": "Field Day",
         "visibility": "show", "fields": {}, "source_links": []},
        {"fact_id": "far", "fact_type": "event", "title": "June 2027 graduation",
         "visibility": "show", "fields": {}, "source_links": []},
        {"fact_id": "undated", "fact_type": "requirement", "title": "Bring purple sneakers",
         "visibility": "show", "fields": {"required_gear": "Purple sneakers"},
         "source_links": []},
    ], "occurrences": [
        {"occurrence_id": "o1", "fact_id": "near", "date": "2026-09-10"},
        {"occurrence_id": "o2", "fact_id": "far", "date": "2027-06-01"},
    ], "relationships": []}
    html, text = render_journal_letter(graph, as_of="2026-09-07")
    assert "Field Day" in html
    assert "June 2027 graduation" not in html
    assert "Bring purple sneakers" in html
    assert "Purple sneakers" in html
    assert "June 2027 graduation" not in text


def test_dated_action_renders_once_and_related_occurrence_suppression_is_exact():
    graph = graph_fixture()
    graph["facts"].append({"fact_id": "fee", "fact_type": "action",
                           "title": "Pay club fee", "child": "Areef",
                           "visibility": "show", "fields": {"amount": "$25"},
                           "source_links": []})
    graph["occurrences"].append({"occurrence_id": "o-fee", "fact_id": "fee",
                                 "date": "2026-09-09", "time": None,
                                 "location": None})
    html, text = render_journal_letter(graph, as_of="2026-09-07")
    assert html.count("Pay club fee") == 1
    assert "$25" in html
    assert html.count("Pack water bottle") == 1


def test_end_to_end_shadow_writes_only_shadow_artifacts(tmp_path, monkeypatch):
    customer = tmp_path / "dailynest.db"
    connection = sqlite3.connect(customer)
    connection.execute("CREATE TABLE users (id TEXT, email TEXT, household_id TEXT)")
    connection.execute("INSERT INTO users VALUES ('u1', 'parent@example.com', 'hh1')")
    connection.commit()
    before = connection.execute("SELECT * FROM users").fetchall()
    connection.close()
    monkeypatch.setenv("DATABASE_PATH", str(customer))

    class Mailbox:
        def iter_email_details(self, since, include_source_parts):
            yield {"id": "m1", "threadId": "t1", "subject": "Field Day",
                   "sender": "school@example.org",
                   "date": "Sun, 07 Sep 2026 12:00:00 +0000",
                   "source_body": "Field Day is September 15",
                   "body": "Field Day is September 15", "source_parts": []}

    def writer(batch, graph):
        item = batch[0]
        return [{
            "operation": "add_fact", "source_ids": [item.source_id],
            "evidence_quotes": {"title": "Field Day", "date": "September 15"},
                "fact": {"fact_type": "event", "title": "Field Day", "child": None},
                "occurrences": [{"date": "2026-09-15", "time": None,
                                 "location": None}],
                "source_complete": True,
        }], {"model": "fixture", "prompt_version": "p1",
             "schema_version": "s1"}

    report = run_application_shadow(
        "u1", "parent@example.com", day="2026-09-07", now=datetime(
            2026, 9, 7, 12, tzinfo=timezone.utc),
        gmail_factory=lambda member: Mailbox(),
        calendar_factory=lambda member: None, writer=writer)
    assert report["ok"] is True, report
    assert report["proof"] == {"email_sent": False,
                               "customer_tables_written": False}
    assert "Field Day" in open(report["html_path"], encoding="utf-8").read()
    connection = sqlite3.connect(customer)
    assert connection.execute("SELECT * FROM users").fetchall() == before
    connection.close()
    assert (tmp_path / "letter_ledger" / "journal" /
            f"{_household_key('hh1')}.sqlite").exists()


def test_corrupt_application_journal_skips_day_and_records_one_admin_failure(
        tmp_path, monkeypatch):
    customer = tmp_path / "dailynest.db"
    connection = sqlite3.connect(customer)
    connection.execute("CREATE TABLE users (id TEXT, email TEXT, household_id TEXT)")
    connection.execute("INSERT INTO users VALUES ('u1', 'parent@example.com', 'hh1')")
    connection.commit(); connection.close()
    monkeypatch.setenv("DATABASE_PATH", str(customer))
    folder = tmp_path / "letter_ledger" / "journal"
    folder.mkdir(parents=True)
    path = folder / f"{_household_key('hh1')}.sqlite"
    path.write_bytes(b"truncated")
    report = run_application_shadow(
        "u1", "parent@example.com", day="2026-09-07",
        now=datetime(2026, 9, 7, 12, tzinfo=timezone.utc))
    assert report["ok"] is False
    assert report["failure"]["code"] == "corrupt_shadow_journal"
    assert not path.exists()
    assert len(list(folder.glob(f"{_household_key('hh1')}.sqlite.corrupt-*"))) == 1
    assert len(list((tmp_path / "letter_ledger" / "runs").glob("*.json"))) == 1


def test_application_report_has_explicit_claim_contract(tmp_path, monkeypatch):
    customer = tmp_path / "dailynest.db"
    connection = sqlite3.connect(customer)
    connection.execute("CREATE TABLE users (id TEXT, email TEXT, household_id TEXT)")
    connection.execute("INSERT INTO users VALUES ('u1', 'parent@example.com', 'hh1')")
    connection.commit(); connection.close()
    monkeypatch.setenv("DATABASE_PATH", str(customer))
    class Mailbox:
        def iter_email_details(self, since, include_source_parts): return iter(())
    report = run_application_shadow(
        "u1", "parent@example.com", day="2026-09-07",
        now=datetime(2026, 9, 7, 12, tzinfo=timezone.utc),
        gmail_factory=lambda member: Mailbox(), calendar_factory=lambda member: None)
    assert report["mode"] == "journal"
    assert report["claim_consumed"] is True


def test_writer_attempt_audit_is_durable_and_revisioned(tmp_path):
    from letter_ledger_journal import Journal

    journal = Journal(tmp_path / "audit.sqlite", household_id="hh")
    journal.record_writer_attempt(
        attempt_id="attempt-1", run_id=None, source_ids=["b", "a"],
        writer_model="model", prompt_version="prompt", schema_version="schema",
        prompt="writer input", raw_response='{"decisions": []}',
        validated_ops=[], rejected_ops=[{"reason": "bad"}],
        graph_revision="rev-1",
        created_at=datetime(2026, 9, 7, 12, tzinfo=timezone.utc))
    row = journal.writer_attempt_rows()[0]
    assert json.loads(row["source_ids"]) == ["b", "a"]
    assert row["raw_response"] == '{"decisions": []}'
    assert row["graph_revision"] == "rev-1"


def test_household_day_claim_allows_only_one_run(tmp_path):
    from letter_ledger_journal import Journal

    journal = Journal(tmp_path / "claims.sqlite", household_id="hh")
    now = datetime(2026, 9, 7, 12, tzinfo=timezone.utc)
    assert journal.start_run("first", "hh", "2026-09-07", now) is True
    assert journal.start_run("second", "hh", "2026-09-07", now) is False


def test_journals_are_keyed_by_household_not_email_local_part(tmp_path, monkeypatch):
    customer = tmp_path / "dailynest.db"
    connection = sqlite3.connect(customer)
    connection.execute("CREATE TABLE users (id TEXT, email TEXT, household_id TEXT)")
    connection.executemany("INSERT INTO users VALUES (?, ?, ?)", [
        ("u1", "parent@one.example", "hh-one"),
        ("u2", "parent@two.example", "hh-two"),
        ("u3", "coparent@one.example", "hh-one"),
    ])
    connection.commit(); connection.close()
    monkeypatch.setenv("DATABASE_PATH", str(customer))
    class Mailbox:
        def iter_email_details(self, since, include_source_parts): return iter(())
    kwargs = {"day": "2026-09-07", "now": datetime(2026, 9, 7, 12,
              tzinfo=timezone.utc), "gmail_factory": lambda member: Mailbox(),
              "calendar_factory": lambda member: None}
    assert run_application_shadow("u1", "parent@one.example", **kwargs)["ok"]
    assert run_application_shadow("u2", "parent@two.example", **kwargs)["ok"]
    assert run_application_shadow("u3", "coparent@one.example", **kwargs)["ok"]
    assert len(list((tmp_path / "letter_ledger" / "journal").glob("*.sqlite"))) == 2
