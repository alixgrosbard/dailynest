import pytest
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


def _single_link_graph(link):
    return {
        "facts": [{"fact_id": "f", "fact_type": "event", "title": "Source-backed event",
                   "visibility": "show", "source_links": [link]}],
        "occurrences": [], "relationships": [],
    }


def test_renderer_turns_current_and_retained_gmail_envelopes_into_signed_daily_nest_links(monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "test-secret")
    graph = _single_link_graph({
        "label": "See email", "url": "https://mail.google.com/mail/u/?authuser=x#all/raw-id",
        "kind": "gmail", "account_user_id": "mailbox-owner", "gmail_id": "raw-id",
        "thread_id": "thread-id",
    })
    html, _ = render_journal_letter(graph, as_of="2026-09-07")
    assert 'href="https://dailynest.io/email/raw-id?u=mailbox-owner&amp;t=' in html
    assert "mail.google.com" not in html


def test_renderer_never_substitutes_thread_id_for_missing_native_message_id(monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "test-secret")
    graph = _single_link_graph({
        "label": "See email", "url": "https://mail.google.com/mail/u/?authuser=x#all/thread-id",
        "kind": "gmail", "account_user_id": "mailbox-owner", "gmail_id": "",
        "thread_id": "thread-id",
    })
    html, _ = render_journal_letter(graph, as_of="2026-09-07")
    assert "mail.google.com" not in html
    assert "See email" not in html


def test_renderer_preserves_retained_web_and_pdf_source_urls(monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "test-secret")
    url = "https://school.example/calendar.pdf"
    graph = _single_link_graph({
        "label": "See source", "url": url, "kind": "attachment",
        "account_user_id": "mailbox-owner", "gmail_id": "raw-id",
        "thread_id": "thread-id",
    })
    html, _ = render_journal_letter(graph, as_of="2026-09-07")
    assert f'href="{url}"' in html
    assert "See source" in html


def test_renderer_fails_closed_for_gmail_envelope_without_owner(monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "test-secret")
    graph = _single_link_graph({
        "label": "See email", "url": "https://mail.google.com/mail/u/?authuser=x#all/raw-id",
        "kind": "gmail", "account_user_id": "", "gmail_id": "raw-id",
        "thread_id": "thread-id",
    })
    html, _ = render_journal_letter(graph, as_of="2026-09-07")
    assert "mail.google.com" not in html
    assert "See email" not in html


def test_renderer_fails_closed_without_the_live_signing_secret(monkeypatch):
    monkeypatch.delenv("SECRET_KEY", raising=False)
    graph = _single_link_graph({
        "label": "See email", "url": "https://mail.google.com:443/mail/u/x",
        "kind": "gmail", "account_user_id": "mailbox-owner", "gmail_id": "raw-id",
    })
    html, _ = render_journal_letter(graph, as_of="2026-09-07")
    assert "mail.google.com" not in html
    assert "See email" not in html


def test_renderer_rejects_a_lookalike_gmail_host(monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "test-secret")
    graph = _single_link_graph({
        "label": "See source", "url": "https://mail.google.com.evil.example/message",
        "kind": "attachment", "account_user_id": "mailbox-owner", "gmail_id": "raw-id",
    })
    html, _ = render_journal_letter(graph, as_of="2026-09-07")
    assert "mail.google.com.evil" not in html
    assert "See source" not in html


def test_renderer_has_truthful_empty_state():
    html, text = render_journal_letter(
        {"facts": [], "occurrences": [], "relationships": []},
        as_of="2026-09-07")
    assert "No upcoming kid information is confirmed yet" not in html
    diagnostic = "No display items in this window; source completeness unverified"
    assert diagnostic in html
    assert diagnostic in text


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


def test_dated_actions_render_under_every_actual_due_date_not_to_do():
    graph = {"facts": [{
        "fact_id": "forms", "fact_type": "action", "title": "Submit weekly form",
        "visibility": "show", "fields": {"owner": "Parent"}, "source_links": [],
    }], "occurrences": [
        {"occurrence_id": "form-1", "fact_id": "forms", "date": "2026-09-09"},
        {"occurrence_id": "form-2", "fact_id": "forms", "date": "2026-09-16"},
    ], "relationships": []}

    html, text = render_journal_letter(graph, as_of="2026-09-07")

    assert html.count("Submit weekly form") == 2
    assert html.index("Wednesday, September 9") < html.index("Submit weekly form")
    assert html.index("Wednesday, September 16") < html.rindex("Submit weekly form")
    assert "To-do" not in html
    assert text.count("Submit weekly form") == 2


def test_only_undated_and_overdue_actions_render_in_to_do():
    graph = {"facts": [
        {"fact_id": "undated", "fact_type": "action", "title": "Choose a lunch",
         "visibility": "show", "fields": {}, "source_links": []},
        {"fact_id": "overdue", "fact_type": "action", "title": "Return permission slip",
         "visibility": "show", "fields": {}, "source_links": []},
        {"fact_id": "later", "fact_type": "action", "title": "Pay spring tuition",
         "visibility": "show", "fields": {}, "source_links": []},
    ], "occurrences": [
        {"occurrence_id": "past", "fact_id": "overdue", "date": "2026-09-05"},
        {"occurrence_id": "future", "fact_id": "later", "date": "2027-01-10"},
    ], "relationships": []}

    html, text = render_journal_letter(graph, as_of="2026-09-07")

    assert "To-do" in html
    assert "Choose a lunch" in html
    assert "Return permission slip" in html
    assert "Deadline: Saturday, September 5" in html
    assert "Pay spring tuition" not in html
    assert "Deadline: Saturday, September 5" in text


def test_nested_exact_occurrence_preserves_its_date_time_location_and_field_labels():
    graph = {"facts": [
        {"fact_id": "class", "fact_type": "event", "title": "Soccer practice",
         "visibility": "show", "fields": {}, "source_links": []},
        {"fact_id": "pickup", "fact_type": "requirement", "title": "Equipment pickup",
         "visibility": "show", "fields": {"confirmation_code": "ABC 123"},
         "source_links": []},
    ], "occurrences": [
        {"occurrence_id": "class-1", "fact_id": "class", "date": "2026-09-10",
         "time": "16:00", "location": "Main field"},
        {"occurrence_id": "pickup-1", "fact_id": "pickup", "date": "2026-09-08",
         "time": "15:30", "location": "Equipment shed"},
    ], "relationships": [{
        "relationship_id": "rel", "from_fact_id": "pickup",
        "from_occurrence_id": "pickup-1", "to_fact_id": "class",
        "to_occurrence_id": "class-1", "relationship_type": "preparation",
    }]}

    html, text = render_journal_letter(graph, as_of="2026-09-07")

    assert html.count("Equipment pickup") == 1
    assert "Tuesday, September 8" in html
    assert "3:30 PM" in html and "Equipment shed" in html
    assert "Confirmation code: ABC 123" in html
    assert "Tuesday, September 8" in text


def test_relationship_chains_cycles_and_multiple_parents_conserve_occurrences():
    facts = [{"fact_id": name, "fact_type": "event", "title": name.upper(),
              "visibility": "show", "fields": {}, "source_links": []}
             for name in ("a", "b", "c", "d")]
    occurrences = [{"occurrence_id": f"o-{name}", "fact_id": name,
                    "date": f"2026-09-{day:02d}"}
                   for name, day in zip(("a", "b", "c", "d"), (8, 9, 10, 11))]
    relationships = [
        {"relationship_id": "ab", "from_fact_id": "a", "from_occurrence_id": "o-a",
         "to_fact_id": "b", "to_occurrence_id": "o-b", "relationship_type": "context"},
        {"relationship_id": "bc", "from_fact_id": "b", "from_occurrence_id": "o-b",
         "to_fact_id": "c", "to_occurrence_id": "o-c", "relationship_type": "context"},
        {"relationship_id": "ca", "from_fact_id": "c", "from_occurrence_id": "o-c",
         "to_fact_id": "a", "to_occurrence_id": "o-a", "relationship_type": "context"},
        {"relationship_id": "ad", "from_fact_id": "a", "from_occurrence_id": "o-a",
         "to_fact_id": "d", "to_occurrence_id": "o-d", "relationship_type": "context"},
    ]

    html, text = render_journal_letter(
        {"facts": facts, "occurrences": occurrences, "relationships": relationships},
        as_of="2026-09-07")

    for title in ("A", "B", "C", "D"):
        assert html.count(f"<strong>{title}</strong>") == 1
        assert text.count(title) == 1


def test_relationship_does_not_suppress_source_when_parent_is_absent_or_hidden():
    graph = {"facts": [
        {"fact_id": "source", "fact_type": "event", "title": "Visible source",
         "visibility": "show", "fields": {}, "source_links": []},
        {"fact_id": "hidden", "fact_type": "event", "title": "Hidden parent",
         "visibility": "resolved", "fields": {}, "source_links": []},
    ], "occurrences": [
        {"occurrence_id": "source-o", "fact_id": "source", "date": "2026-09-09"},
        {"occurrence_id": "hidden-o", "fact_id": "hidden", "date": "2026-09-10"},
    ], "relationships": [
        {"relationship_id": "hidden", "from_fact_id": "source",
         "from_occurrence_id": "source-o", "to_fact_id": "hidden",
         "to_occurrence_id": "hidden-o", "relationship_type": "context"},
        {"relationship_id": "missing", "from_fact_id": "source",
         "from_occurrence_id": "source-o", "to_fact_id": "missing",
         "to_occurrence_id": "missing-o", "relationship_type": "context"},
    ]}

    html, _ = render_journal_letter(graph, as_of="2026-09-07")

    assert html.count("Visible source") == 1
    assert "Hidden parent" not in html


def test_renderer_allows_safe_source_links_and_drops_unsafe_schemes():
    graph = {"facts": [{
        "fact_id": "links", "fact_type": "context", "title": "Links",
        "visibility": "show", "fields": {}, "source_links": [
            {"label": "Web", "url": "https://example.org/item"},
            {"label": "Mail", "url": "mailto:school@example.org"},
            {"label": "Bad", "url": "javascript:alert(1)"},
            {"label": "Data", "url": "data:text/html,bad"},
        ],
    }], "occurrences": [], "relationships": []}

    html, _ = render_journal_letter(graph, as_of="2026-09-07")

    assert 'href="https://example.org/item"' in html
    assert 'href="mailto:school@example.org"' in html
    assert "javascript:" not in html and "data:text" not in html
    assert ">Bad<" not in html and ">Data<" not in html


def test_empty_and_fully_filtered_graphs_use_source_completeness_diagnostic():
    expected = "No display items in this window; source completeness unverified"
    for graph in (
        {"facts": [], "occurrences": [], "relationships": []},
        {"facts": [{"fact_id": "far", "fact_type": "event", "title": "Far away",
                    "visibility": "show", "fields": {}, "source_links": []}],
         "occurrences": [{"occurrence_id": "far-o", "fact_id": "far",
                          "date": "2027-09-08"}], "relationships": []},
    ):
        before = deepcopy(graph)
        html, text = render_journal_letter(graph, as_of="2026-09-07")
        assert expected in html and expected in text
        assert "needs source review" not in html.lower()
        assert graph == before


def test_undated_occurrences_render_independently_with_time_and_location():
    graph = {"facts": [
        {"fact_id": "action", "fact_type": "action", "title": "Call the office",
         "child": "Lucie", "visibility": "show", "fields": {}, "source_links": []},
        {"fact_id": "note", "fact_type": "context", "title": "Office hours",
         "visibility": "show", "fields": {}, "source_links": []},
    ], "occurrences": [
        {"occurrence_id": "a1", "fact_id": "action", "date": None,
         "time": "09:00", "location": "Main office"},
        {"occurrence_id": "a2", "fact_id": "action", "date": None,
         "time": "15:00", "location": "Lower school"},
        {"occurrence_id": "n1", "fact_id": "note", "date": None,
         "time": "08:00", "location": "Front desk"},
    ], "relationships": []}

    html, text = render_journal_letter(graph, as_of="2026-09-07")

    assert html.count("Call the office") == 2
    assert "9:00 AM" in html and "3:00 PM" in html
    assert "Main office" in html and "Lower school" in html
    assert html.count("Office hours") == 1 and "Front desk" in html
    assert "Lucie" in text


def test_cancelled_occurrence_does_not_resurrect_as_undated_fact():
    graph = {"facts": [
        {"fact_id": "cancelled", "fact_type": "event", "title": "Cancelled class",
         "visibility": "show", "fields": {}, "source_links": []},
        {"fact_id": "change", "fact_type": "change", "title": "Class was cancelled",
         "visibility": "show", "fields": {"reason": "Teacher unavailable"},
         "source_links": []},
    ], "occurrences": [
        {"occurrence_id": "cancelled-o", "fact_id": "cancelled", "date": "2026-09-09",
         "status": "cancelled"},
        {"occurrence_id": "change-o", "fact_id": "change", "date": "2026-09-08"},
    ], "relationships": []}

    html, _ = render_journal_letter(graph, as_of="2026-09-07")

    assert "Cancelled class" not in html
    assert "Class was cancelled" in html
    assert "Reason: Teacher unavailable" in html


def test_multiple_overdue_action_occurrences_keep_every_deadline():
    graph = {"facts": [{"fact_id": "forms", "fact_type": "action",
                        "title": "Submit forms", "visibility": "show",
                        "fields": {}, "source_links": []}],
             "occurrences": [
                 {"occurrence_id": "old-1", "fact_id": "forms", "date": "2026-09-03"},
                 {"occurrence_id": "old-2", "fact_id": "forms", "date": "2026-09-05"},
             ], "relationships": []}

    html, _ = render_journal_letter(graph, as_of="2026-09-07")

    assert html.count("Submit forms") == 2
    assert "Deadline: Thursday, September 3" in html
    assert "Deadline: Saturday, September 5" in html


def test_fact_level_relationship_with_other_active_occurrences_stays_standalone():
    graph = {"facts": [
        {"fact_id": "series", "fact_type": "event", "title": "Weekly club",
         "visibility": "show", "fields": {}, "source_links": []},
        {"fact_id": "parent", "fact_type": "event", "title": "School day",
         "visibility": "show", "fields": {}, "source_links": []},
    ], "occurrences": [
        {"occurrence_id": "series-now", "fact_id": "series", "date": "2026-09-09"},
        {"occurrence_id": "series-later", "fact_id": "series", "date": "2027-01-09"},
        {"occurrence_id": "parent-o", "fact_id": "parent", "date": "2026-09-10"},
    ], "relationships": [{"relationship_id": "ambiguous", "from_fact_id": "series",
                           "from_occurrence_id": None, "to_fact_id": "parent",
                           "to_occurrence_id": "parent-o", "relationship_type": "context"}]}

    html, _ = render_journal_letter(graph, as_of="2026-09-07")

    assert html.count("Weekly club") == 1
    assert html.index("Weekly club") < html.index("School day")


def test_malformed_source_url_is_ignored_and_plain_text_keeps_child():
    graph = {"facts": [{"fact_id": "one", "fact_type": "context", "title": "Note",
                        "child": "Areef", "visibility": "show", "fields": {},
                        "source_links": [{"label": "Broken", "url": "http://["}]}],
             "occurrences": [], "relationships": []}

    html, text = render_journal_letter(graph, as_of="2026-09-07")

    assert "Broken" not in html
    assert "Areef" in text


@pytest.mark.sqlite_only("the Ledger shadow reads a standalone SQLite customer file named by DATABASE_PATH")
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


@pytest.mark.sqlite_only("the Ledger shadow reads a standalone SQLite customer file named by DATABASE_PATH")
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


@pytest.mark.sqlite_only("the Ledger shadow reads a standalone SQLite customer file named by DATABASE_PATH")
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


def test_incomplete_household_day_claim_can_resume(tmp_path):
    from letter_ledger_journal import Journal

    journal = Journal(tmp_path / "claims.sqlite", household_id="hh")
    now = datetime(2026, 9, 7, 12, tzinfo=timezone.utc)
    assert journal.start_run("first", "hh", "2026-09-07", now) is True
    journal.finish_run("first", "incomplete", now, 0, "intake_budget", {})

    assert journal.start_run("resumed", "hh", "2026-09-07", now) is True


def test_interrupted_household_day_claim_can_resume_after_writer_lock_recovers(tmp_path):
    from letter_ledger_journal import Journal

    journal = Journal(tmp_path / "claims.sqlite", household_id="hh")
    now = datetime(2026, 9, 7, 12, tzinfo=timezone.utc)
    assert journal.start_run("interrupted", "hh", "2026-09-07", now) is True

    assert journal.start_run(
        "resumed", "hh", "2026-09-07", now, allow_interrupted=True) is True


@pytest.mark.sqlite_only("the Ledger shadow reads a standalone SQLite customer file named by DATABASE_PATH")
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
