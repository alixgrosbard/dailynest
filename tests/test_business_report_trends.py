"""The morning report says trends and work, never a pile of mistakes.

Founder 2026-09-29, after the report listed 5 of 85 mistakes and hid the
rest: "i will not read it all, i need, instead, a summary of trends and
what you have fixed / what you are fixing next." And: "YOU CANNOT GET A
DATE WRONG." So wrong dates are always the first trend line, even at zero.
"""

import json
from datetime import date, datetime, timedelta, timezone

import business_report_trends as trends
from business_report import _render, build_business_report

DAY = date(2026, 9, 28)


def _bucket(checked, **kinds):
    return {"checked": set(checked), "kinds": {k: set(v) for k, v in kinds.items()}}


class TestSummarize:
    def test_wrong_dates_lead_even_at_zero(self):
        by_day = {DAY: _bucket(["a", "b"], repeat=["a"])}
        out = trends.summarize(by_day, DAY)
        assert out["kinds"][0]["key"] == "wrong_date"
        assert out["kinds"][0]["families"] == 0
        assert out["kinds"][1]["key"] == "repeat"

    def test_counts_families_not_mistakes_and_compares_with_the_week_before(self):
        by_day = {
            DAY: _bucket(["a", "b", "c", "d"], wrong_date=["a", "b"], repeat=["b", "c"]),
            DAY - timedelta(days=1): _bucket(["a", "b"], wrong_date=["a"]),
            DAY - timedelta(days=2): _bucket(["a", "b"], wrong_date=["a", "b"]),
        }
        out = trends.summarize(by_day, DAY)
        assert out["checked"] == 4
        assert out["with_mistake"] == 3            # a, b, c: b counted once
        assert out["week_avg_with_mistake"] == 1.5
        wrong_date = next(k for k in out["kinds"] if k["key"] == "wrong_date")
        assert wrong_date["families"] == 2 and wrong_date["week_avg"] == 1.5

    def test_no_graded_letters_yesterday_is_not_a_zero(self):
        out = trends.summarize({DAY - timedelta(days=1): _bucket(["a"])}, DAY)
        assert out["status"] == "unavailable"


def _review(db, receipt, email, sent_at, *categories):
    import business_report_quality as quality
    quality._ensure_schema(db)
    quality._persist_review(db, {
        "receipt_id": receipt, "user_id": email, "email": email,
        "sent_at": sent_at, "html_sha256": "a" * 64,
        "delivery_facts": {}, "source_ids": [], "source_hashes": {},
        "source_scope_complete": True, "review_status": "complete",
        "grade": "checked", "notes": [], "reviewed_at": sent_at,
        "findings": [{"email": email, "category": c, "summary": "x",
                      "receipt_id": receipt, "evidence": {}} for c in categories],
    })


def _standard(db, email, day, *rules):
    import letter_standard
    db.log_quality_event(
        user_id=email, kind="letter_standard", user_email=email, severity="fail",
        detail=json.dumps({
            "digest_history_id": email + day.isoformat(), "email": email,
            "html_source": "resend", "report_day": day.isoformat(),
            "standard_version": letter_standard.STANDARD_VERSION,
            "findings": [{"rule": r, "hard": letter_standard.rule_is_hard(r),
                          "detail": "x"} for r in rules]}))


class TestReadsBothGraders:
    def test_a_7pm_letter_counts_on_its_own_eastern_day(self, temp_db):
        # 23:05 UTC on Sep 28 is 7:05pm ET on Sep 28; 01:00 UTC Sep 29 is
        # 9pm ET on Sep 28 too.
        _review(temp_db, "r1", "a@x.com", "2026-09-28T23:05:00+00:00", "wrong_date")
        _review(temp_db, "r2", "b@x.com", "2026-09-29T01:00:00+00:00")
        _review(temp_db, "r3", "c@x.com", "2026-09-29T12:00:00+00:00", "wrong_date")
        out = trends.problem_trends(temp_db, DAY)
        assert out["checked"] == 2
        assert out["kinds"][0] == {"key": "wrong_date", "label": "Wrong date",
                                   "families": 1, "week_avg": None}

    def test_letter_check_adds_repeats_and_ignores_polish_rules(self, temp_db):
        _review(temp_db, "r1", "a@x.com", "2026-09-28T11:00:00+00:00")
        _standard(temp_db, "a@x.com", DAY, "one_fact_one_row", "has_source")
        _standard(temp_db, "b@x.com", DAY, "short_todo_list")
        out = trends.problem_trends(temp_db, DAY)
        keys = {k["key"]: k["families"] for k in out["kinds"]}
        assert keys["repeat"] == 1
        assert keys["long_todo"] == 1
        assert "has_source" not in keys and "no_link" not in keys
        # A long to-do list is extra work, not a mistake: a trend line only.
        assert out["checked"] == 2 and out["with_mistake"] == 1

    def test_an_unreviewed_letter_is_not_a_clean_letter(self, temp_db):
        _review(temp_db, "r1", "a@x.com", "2026-09-28T11:00:00+00:00", "wrong_date")
        import business_report_quality as quality
        with temp_db._connection() as conn:
            conn.execute("UPDATE business_report_quality_reviews SET review_status='unavailable'")
        _review(temp_db, "r2", "b@x.com", "2026-09-28T11:00:00+00:00")
        out = trends.problem_trends(temp_db, DAY)
        assert out["checked"] == 1 and out["with_mistake"] == 0
        assert quality  # reviewer module still importable

    def test_a_crashed_check_is_not_a_mistake_and_ungradable_is_not_clean(self, temp_db):
        import letter_standard
        temp_db.log_quality_event(
            user_id="a", kind="letter_standard", user_email="a@x.com", severity="fail",
            detail=json.dumps({
                "digest_history_id": 1, "email": "a@x.com", "html_source": "resend",
                "report_day": DAY.isoformat(),
                "standard_version": letter_standard.STANDARD_VERSION,
                "findings": [{"rule": "kid_pill_matches_words", "hard": False,
                              "detail": "check crashed: boom"}]}))
        _standard(temp_db, "b@x.com", DAY, "ungradable")
        out = trends.problem_trends(temp_db, DAY)
        assert out["checked"] == 1 and out["with_mistake"] == 0

    def test_a_grader_with_nothing_for_a_delivered_day_is_named(self, temp_db):
        _review(temp_db, "r1", "a@x.com", "2026-09-28T11:00:00+00:00")
        out = trends.problem_trends(temp_db, DAY, delivered=5)
        assert out["unread"] == ["letter check"]

    def test_a_new_kind_has_no_average_from_before_it_existed(self):
        by_day = {
            date(2026, 10, 2): _bucket(["a"], long_todo=["a"]),
            date(2026, 9, 29): _bucket(["a"]),          # before the rule
            date(2026, 10, 1): _bucket(["a"], long_todo=["a"]),
        }
        out = trends.summarize(by_day, date(2026, 10, 2))
        long_todo = next(k for k in out["kinds"] if k["key"] == "long_todo")
        assert long_todo["week_avg"] == 1.0

    def test_nothing_graded_reads_as_unavailable(self, temp_db):
        assert trends.problem_trends(temp_db, DAY)["status"] == "unavailable"


def _page(**props):
    return {"properties": props, "title": props.get("Name") or props.get("What") or "",
            "last_edited_time": props.pop("_edited", "")}


class TestWork:
    def test_shipped_names_live_and_merged_fixes_from_the_last_week(self):
        pages = [
            _page(What="To-dos at the bottom", Status="Merged", Type="Fix shipped", Date="2026-09-29"),
            _page(What="Canceled replaces the original", Status="Live", Type="Fix shipped", Date="2026-09-27"),
            _page(What="Old fix", Status="Live", Type="Fix shipped", Date="2026-09-10"),
            _page(What="A finding", Status="Insight", Type="Discovery", Date="2026-09-28"),
        ]
        out = trends.shipped(pages, DAY)
        assert [(i["title"], i["live"]) for i in out] == [
            ("To-dos at the bottom", False), ("Canceled replaces the original", True)]

    def test_in_flight_skips_done_parked_and_waiting_on_you(self):
        pages = [
            _page(Name="Fix wrong dates", Column="Build", Status="In progress", _edited="2026-09-29T10:00"),
            _page(Name="Report rebuild", Column="Review", Status="In progress", _edited="2026-09-29T11:00"),
            _page(Name="Done thing", Column="Done", Status="Done"),
            _page(Name="Parked thing", Column="Parked", Status="In progress"),
            _page(Name="Pick a price", Column="Waiting on you", Status="In progress"),
        ]
        out = trends.in_flight(pages)
        assert [(i["title"], i["where"]) for i in out] == [
            ("Report rebuild", "in review"), ("Fix wrong dates", "being built")]


def _data():
    return {
        "report_date": "2026-09-28",
        "delivery": {"status": "complete", "submitted": 57, "delivered": 57,
                     "failed": 0, "rows": [], "problems": []},
        "engagement": {"status": "complete", "flagged": [{"email": "a@x.com"}],
                       "totals": {"current_sent": 100, "current_opened": 40,
                                  "previous_sent": 50, "previous_opened": 25}},
        "activation": {"status": "complete", "new_households": 0, "first_deliveries": 0,
                       "stuck": [{"email": "new@x.com", "reason": "x"}]},
        "finances": {"status": "complete", "payments": 0, "failed_payments": 0,
                     "cancellations_scheduled": 0, "cancellations_effective": 1},
    }


class TestReport:
    def test_leads_with_one_number_and_lists_no_individual_mistakes(self):
        summary = trends.summarize({
            DAY: _bucket(["a@x.com", "b@x.com", "c@x.com"], wrong_date=["a@x.com"],
                         repeat=["b@x.com"]),
            DAY - timedelta(days=1): _bucket(["a@x.com", "b@x.com"], repeat=["a@x.com"]),
        }, DAY)
        finding = {"email": "a@x.com", "category": "wrong_date",
                   "summary": "Noble Knights' Day is October 22, not October 3."}
        subject, html, text = _render(
            _data(), {"status": "complete", "total": 3, "reviewed": 3,
                     "needs_attention": 1, "findings": [finding]},
            {"status": "available", "items": []},
            repair={"status": "complete", "needs_ok": 0, "correction_approval_pending": 0,
                    "correction_pending": 0, "new": 0, "active": 0, "proven": 0, "repeated": 0},
            trends=summary,
            work={"status": "complete",
                  "shipped": [{"title": "To-dos at the bottom", "live": False, "date": "2026-09-29"}],
                  "next": [{"title": "Fix wrong dates", "where": "being built"}]})
        assert subject == "DailyNest report, Mon Sep 28: no decision needed"
        lines = text.splitlines()
        assert lines[0] == "Your decision today"
        assert "No decision needed in this report." in lines[1]
        assert "A specific repair request will arrive in a separate email." in text
        assert text.index("Your decision today") < text.index("Letter quality yesterday")
        trend_at = lines.index("Trends: kinds of mistakes, families affected")
        assert lines[trend_at + 1].startswith("• Wrong date: 1 family, up from 0 a day")
        assert "Merged, goes live at the next deploy: To-dos at the bottom" in text
        assert "Fix wrong dates (being built)" in text
        assert "Noble Knights" not in text and "a@x.com" not in text
        assert "Opens: 40% of letters" in text and "compared with 50%" in text
        assert "1 cancellations scheduled" not in text
        assert "0 cancellations scheduled, 1 took effect" in text
        assert "Waiting on you" not in text      # nothing waiting, no section

    def test_a_real_decision_leads_and_subject_does_not_say_no_decision(self):
        subject, _, text = _render(
            _data(), {"status": "complete", "total": 57, "reviewed": 53},
            {"status": "available", "items": [{
                "title": "Choose a price", "request_text": "Pick the price", "url": "https://example.com/price"}]},
            repair={"status": "complete", "needs_ok": 0, "correction_approval_pending": 0,
                    "correction_pending": 0, "new": 0, "active": 0, "proven": 0, "repeated": 0},
            trends={"status": "complete", "checked": 57, "with_mistake": 35,
                    "week_avg_with_mistake": 14, "kinds": []},
            work={"status": "complete", "shipped": [], "next": []},
            fix_check={"status": "unavailable"})
        assert "decision needed" in subject.lower()
        assert text.splitlines()[1].startswith("• Choose a price: Pick the price")
        assert "No decision needed" not in text

    def test_quality_states_review_limit_and_proof_is_not_code_live(self):
        subject, _, text = _render(
            _data(), {"status": "partial", "total": 57, "reviewed": 53},
            {"status": "available", "items": []},
            repair={"status": "complete", "needs_ok": 0, "correction_approval_pending": 0,
                    "correction_pending": 0, "new": 0, "active": 0, "proven": 0, "repeated": 0},
            trends={"status": "complete", "checked": 57, "with_mistake": 35,
                    "week_avg_with_mistake": 14, "kinds": []},
            work={"status": "complete", "shipped": [
                {"title": "Better date checks", "live": True}], "next": []},
            fix_check={"status": "unavailable"})
        assert "53 of 57 delivered letters had some fact-checking" in text
        assert "Checked letters may still have unchecked parts" in text
        assert "35 of 57 families" in text
        assert "No repair from this queue has been proven in a later delivered letter" in text
        assert "Live: Better date checks" in text
        assert "Live: Better date checks" not in text.split("Proof of fixes")[1].split("Trends:")[0]
        assert "no decision needed" in subject.lower()

    def test_parent_draft_waiting_for_ok_is_a_real_decision(self):
        subject, _, text = _render(
            _data(), {"status": "complete", "total": 0, "reviewed": 0},
            {"status": "available", "items": []},
            repair={"status": "complete", "needs_ok": 0,
                    "correction_pending": 1, "correction_approval_pending": 1,
                    "new": 0, "active": 0, "proven": 0, "repeated": 0},
            trends={"status": "unavailable"},
            work={"status": "complete", "shipped": [], "next": []},
            fix_check={"status": "unavailable"})
        assert "decision needed" in subject.lower()
        assert "1 parent correction draft awaits your OK" in text.split("Letter quality yesterday")[0]

    def test_unavailable_repair_queue_is_not_an_all_clear(self):
        subject, _, text = _render(
            _data(), {"status": "unavailable"},
            {"status": "available", "items": []},
            repair={"status": "unavailable"},
            trends={"status": "unavailable"},
            work={"status": "complete", "shipped": [], "next": []},
            fix_check={"status": "unavailable"})
        assert "decisions need checking" in subject.lower()
        assert "couldn't check repair approvals" in text.split("Letter quality yesterday")[0]
        assert "No decision needed" not in text

    def test_all_letters_partly_checked_does_not_sound_fully_cleared(self):
        _, _, text = _render(
            _data(), {"status": "partial", "total": 57, "reviewed": 57},
            {"status": "available", "items": []},
            repair={"status": "complete", "needs_ok": 0, "correction_approval_pending": 0,
                    "correction_pending": 0, "new": 0, "active": 0, "proven": 0, "repeated": 0},
            trends={"status": "complete", "checked": 57, "with_mistake": 35,
                    "week_avg_with_mistake": None, "kinds": []},
            work={"status": "complete", "shipped": [], "next": []},
            fix_check={"status": "unavailable"})
        assert "All 57 delivered letters had some fact-checking, but some parts were not checked" in text
        assert "57 of 57 delivered letters were fact-checked" not in text


def test_a_fix_merged_two_weeks_ago_that_went_live_this_week_is_listed():
    page = _page(What="Canceled replaces the original", Status="Live",
                 Type="Fix shipped", Date="2026-09-15")
    page["last_edited_time"] = "2026-09-28T14:00:00.000Z"
    assert [i["title"] for i in trends.shipped([page], DAY)] == ["Canceled replaces the original"]


def test_production_log_is_read_with_a_date_filter():
    calls = []

    class Raw:
        class databases:
            @staticmethod
            def query(**kwargs):
                calls.append(kwargs)
                return {"results": [], "has_more": False}

    class Client:
        _client = Raw()

        def _parse_database_row(self, page):
            return page

        def query_database_pages(self, database_id):
            raise AssertionError("the whole board must not be read")

    trends._query(Client(), trends.PRODUCTION_LOG_DB, since=date(2026, 8, 29))
    assert calls[0]["filter"] == {"property": "Date", "date": {"on_or_after": "2026-08-29"}}


class TestMistakesPage:
    def test_lists_every_wrong_date_and_nothing_else(self, temp_db):
        import business_report_quality as quality
        quality._ensure_schema(temp_db)
        now = datetime(2026, 9, 29, 12, tzinfo=timezone.utc)

        def add(receipt, email, category, said, source):
            quality._persist_review(temp_db, {
                "receipt_id": receipt, "user_id": email, "email": email,
                "sent_at": "2026-09-28T11:00:00+00:00", "html_sha256": "a" * 64,
                "delivery_facts": {}, "source_ids": [], "source_hashes": {},
                "source_scope_complete": True, "review_status": "complete",
                "grade": "checked", "notes": [], "reviewed_at": "2026-09-28T13:00:00+00:00",
                "findings": [{"email": email, "category": category,
                              "summary": "Noble Knights' Day is October 22, not October 3.",
                              "receipt_id": receipt,
                              "evidence": {"delivered_quote": said, "source_quote": source}}]})

        add("r1", "lindsay@x.com", "wrong_date", "Sat, Oct 3: Noble Knights' Day",
            "Lower School Noble Knights' Day, October 22")
        add("r2", "josh@x.com", "wrong_location", "Room 104", "1st Floor P+T Room")
        dates = trends.list_fact_mistakes(temp_db, kind="wrong_date", days=7, now=now)
        assert [(d["family"], d["summary"]) for d in dates] == [
            ("lindsay@x.com", "Noble Knights' Day is October 22, not October 3.")]
        assert len(trends.list_fact_mistakes(temp_db, kind="all", days=7, now=now)) == 2

    def test_page_needs_the_admin_key(self, client, monkeypatch):
        monkeypatch.setenv("ADMIN_KEY", "k")
        assert client.get("/admin/letter-mistakes?key=nope").status_code == 404
        resp = client.get("/admin/letter-mistakes?key=k")
        assert resp.status_code == 200
        assert b"Wrong dates in delivered letters" in resp.data
